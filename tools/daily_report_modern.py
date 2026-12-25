#!/usr/bin/env python3
"""Render/send the professional BotA end-of-day Telegram report.

Presentation/measurement only: this script does not alter strategy, thresholds,
pairs, timeframes, cooldowns, SL/TP, watcher decisions, or signal state.
"""
from __future__ import annotations

import argparse
import csv
import http.client
import json
import os
import urllib.parse
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


PAIRS = ("EURUSD", "GBPUSD", "USDJPY")
TELEGRAM_HOST = "api.telegram.org"


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError, OverflowError):
        return default


def _truthy(value: Any) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "y", "on"}


def _load_env_file(path: Path) -> None:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, value = line.split("=", 1)
        key = key.strip()
        if not key.replace("_", "a").isalnum() or key[:1].isdigit():
            continue
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


def _load_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _row_is_day(value: str, day: str) -> bool:
    text = str(value or "").strip()
    if text.startswith(day):
        return True
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return False
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).strftime("%Y-%m-%d") == day


def read_alerts(path: Path, day: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not path.exists():
        return rows
    try:
        with path.open("r", encoding="utf-8", errors="replace", newline="") as handle:
            reader = csv.reader(handle)
            for values in reader:
                if len(values) < 13 or values[0].lower().startswith(("ts", "timestamp")):
                    continue
                if not _row_is_day(values[0], day):
                    continue
                rows.append(
                    {
                        "ts": values[0],
                        "pair": values[1].upper(),
                        "tf": values[2].upper(),
                        "direction": values[3].upper(),
                        "score": _safe_float(values[4]),
                        "confidence": _safe_float(values[5]),
                        "entry": values[6],
                        "sl": values[7],
                        "tp": values[8],
                        "rejected": _truthy(values[10]),
                        "filter_reasons": values[11],
                        "tier": values[22].strip().upper() if len(values) > 22 else "",
                    }
                )
    except (OSError, csv.Error):
        return []
    return rows


def read_pipeline_events(path: Path, day: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    if not path.exists():
        return events
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(item, dict):
                    continue
                if not str(item.get("timestamp_utc", "")).startswith(day):
                    continue
                events.append(item)
    except OSError:
        return []
    return events


def _unique_signals(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[str, ...]] = set()
    output: list[dict[str, Any]] = []
    for row in rows:
        if row["direction"] not in {"BUY", "SELL"} or row["rejected"]:
            continue
        identity = (
            row["pair"],
            row["tf"],
            row.get("tier", ""),
            row["direction"],
            f"{row['score']:.2f}",
            row["entry"],
            row["sl"],
            row["tp"],
        )
        if identity in seen:
            continue
        seen.add(identity)
        output.append(row)
    return output


def _health(mutable_root: Path) -> dict[str, Any]:
    for name in ("vps_orchestrator_health.json", "runtime_health.json"):
        value = _load_json(mutable_root / "state" / name)
        if value:
            return value
    return {}


def _pair_display(pair: str) -> str:
    return f"{pair[:3]}/{pair[3:]}" if len(pair) == 6 else pair


def _watcher_cycle_ids(events: list[dict[str, Any]]) -> set[str]:
    cycle_ids = {
        str(event.get("cycle_id") or "")
        for event in events
        if event.get("component") == "watcher"
        and event.get("event_type") == "component"
        and event.get("status") == "completed"
        and event.get("market_reason") == "MARKET_OPEN"
    }
    cycle_ids.discard("")
    return cycle_ids


def _delivery_stats(events: list[dict[str, Any]]) -> tuple[set[tuple[str, str, str, str]], int]:
    delivered: set[tuple[str, str, str, str]] = set()
    failures = 0
    for event in events:
        if event.get("event_type") != "decision":
            continue
        result = str(event.get("telegram_result", "")).lower()
        identity = (
            str(event.get("pair", "")),
            str(event.get("timeframe", "")),
            str(event.get("outcome", "")),
            str(event.get("server_epoch", "")),
        )
        if result in {"sent", "reconciled_sent", "pass", "success"}:
            delivered.add(identity)
        elif result in {"failed", "definite_failure", "unknown_outcome"}:
            failures += 1
    return delivered, failures


def _runtime_snapshot(health: dict[str, Any]) -> tuple[bool, str, str, str]:
    lifecycle = str(health.get("lifecycle", health.get("bot_mode", "UNKNOWN"))).upper()
    process_liveness = health.get("process_liveness")
    online = lifecycle in {"RUNNING", "HEALTHY"} and process_liveness is not False
    release = str(health.get("release_git_sha", "unknown"))
    runtime_instance = str(health.get("runtime_instance_id", "unknown"))
    return online, lifecycle, release, runtime_instance


def _day_label(day: str) -> str:
    try:
        return datetime.strptime(day, "%Y-%m-%d").strftime("%d %b %Y").upper()
    except ValueError:
        return day


def _is_weekend(day: str) -> bool:
    try:
        return datetime.strptime(day, "%Y-%m-%d").weekday() >= 5
    except ValueError:
        return False


def _shadow_summary(day: str, directory: Path) -> str:
    """Use only the report day's cumulative snapshot. Never expose individual rows."""
    unavailable = "Shadow study · snapshot unavailable"
    try:
        if datetime.strptime(day, "%Y-%m-%d").date().isoformat() != day:
            return unavailable
        data = _load_json(directory / f"{day}.json")
        observed = datetime.fromisoformat(data["observed"])
        if (observed.tzinfo is None or observed.utcoffset().total_seconds() != 0
                or observed.date().isoformat() != day
                or data["start"] != "2026-12-17T18:00:01Z"):
            return unavailable
        label = f"Shadow since 17 Dec · as of {observed:%H:%M} UTC"
        rows, comparison = data["rows"], data["comparison"]
        if data["state"] == "no_signals" and rows == [] and comparison is None:
            return label + "\n0 published signals"
        if data["state"] != "provisional" or not isinstance(rows, list) or not rows:
            return unavailable
        groups = comparison["completed_overlap_clusters"]
        pending = comparison["pending"]
        blocked = comparison["blocked"]
        if any(type(n) is not int or not 0 <= n <= len(rows)
               for n in (groups, pending, blocked)):
            return unavailable
        return (label + f"\nCompleted groups: {groups} · {pending} open"
                f" · {blocked} would be blocked")
    except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
        return unavailable


def _coverage(events, cycles, scans):
    """Check each completed cycle once per pair, including stale decisions."""
    recorded = {pair: set() for pair in PAIRS}
    stale = {pair: set() for pair in PAIRS}
    for event in events:
        pair = event.get("pair")
        if event.get("event_type") != "decision" or pair not in PAIRS:
            continue
        cycle = str(event.get("cycle_id") or "")
        if event.get("outcome") == "candle_stale":
            stale[pair].add(cycle or str(event.get("timestamp_utc")))
        elif cycle in cycles and event.get("alerts_csv_persisted") is True:
            recorded[pair].add(cycle)
    lines, issues = [], []
    expected = len(cycles)
    for pair in PAIRS:
        count = len(recorded[pair])
        label = _pair_display(pair)
        lines.append(f"{label} · {count}/{expected} evaluated · {len(stale[pair])} stale")
        if count != expected:
            issues.append(f"{label} missing {expected - count} evaluations")
        if scans[pair] != count:
            issues.append(f"{label} alert log mismatch ({scans[pair]} rows)")
    if any(stale.values()):
        issues.append("stale prices skipped")
    return lines, issues


def build_report(
    *,
    day: str,
    alerts: list[dict[str, Any]],
    events: list[dict[str, Any]],
    health: dict[str, Any],
    shadow_directory: Path | None = None,
) -> str:
    scans = Counter(row["pair"] for row in alerts if row["pair"] in PAIRS)
    qualified = _unique_signals(alerts)
    tiers = Counter(row.get("tier") for row in qualified)
    unknown = len(qualified) - tiers["GREEN"] - tiers["YELLOW"]
    cycles = _watcher_cycle_ids(events)
    delivered, failures = _delivery_stats(events)
    online, lifecycle, release, instance = _runtime_snapshot(health)
    coverage, issues = _coverage(events, cycles, scans)
    closed = (online and _is_weekend(day) and not cycles and not scans
              and not issues and not failures and not delivered and not qualified)
    if not online:
        issues.append("runtime not proven online")
    if not closed:
        if not cycles:
            issues.append("no market-open watcher completion")
        missing = [pair for pair in PAIRS if not scans[pair]]
        if missing:
            issues.append("missing pair activity: " + ", ".join(missing))
    if failures:
        issues.append(f"Telegram delivery failures: {failures}")
    if unknown:
        issues.append(f"unclassified setups: {unknown}")

    status = "REVIEW REQUIRED" if issues else "MARKET CLOSED" if closed else "NORMAL"
    lines = [
        "📊 BOTA · DAILY MARKET REPORT",
        f"{_day_label(day)} · UTC",
        "",
        ("🟠" if issues else "🟢") + " SYSTEM STATUS",
        f"Runtime: {'ONLINE' if online else lifecycle or 'UNKNOWN'}",
        f"Market-open watcher cycles: {len(cycles)}",
        f"Release: {release[:12]}",
        "",
        "📈 PAIR ACTIVITY",
    ]
    if closed:
        lines.append("Market closed · no scans expected")
    else:
        for pair, line in zip(PAIRS, coverage):
            counts = Counter(r.get("tier") for r in qualified if r["pair"] == pair)
            if counts:
                line += f" · {counts['GREEN']} actionable · {counts['YELLOW']} watchlist"
            lines.append(line)
    lines.extend([
        "",
        "🎯 UNIQUE SETUPS",
        f"Actionable setups: {tiers['GREEN']}",
        f"Watchlist setups: {tiers['YELLOW']}",
        f"Telegram confirmations (all alerts): {len(delivered)}",
    ])
    if qualified:
        for tier, name in (("GREEN", "Actionable"), ("YELLOW", "Watchlist")):
            sides = Counter(r["direction"] for r in qualified if r.get("tier") == tier)
            if sides:
                lines.append(f"{name} · {sides['BUY']} BUY · {sides['SELL']} SELL")
    elif closed:
        lines.append("No trading signal evaluation required.")
    elif not issues:
        lines.append("0 signals. All recorded cycles had coverage for all three pairs.")
    else:
        lines.append("No qualified setups recorded. Review data coverage.")
    if shadow_directory is not None:
        lines.extend(["", _shadow_summary(day, shadow_directory)])
    lines.extend([
        "",
        "⚙️ DATA QUALITY",
        "All 3 pairs observed: " + ("N/A (market closed)" if closed else
                                    "YES" if all(scans[p] for p in PAIRS) else "NO"),
        "Runtime issues: " + ("; ".join(issues) if issues else "None observed"),
        f"Runtime instance: {instance[:8]}",
        "",
        f"BOTA • STATUS: {status}",
    ])
    return "\n".join(lines)


def _telegram_credentials() -> tuple[str, str]:
    token = os.environ.get("TELEGRAM_BOT_TOKEN") or os.environ.get("TELEGRAM_TOKEN") or ""
    chat_id = os.environ.get("TELEGRAM_CHAT_ID") or os.environ.get("CHAT_ID") or ""
    if not token or not chat_id:
        raise ValueError("missing_token_or_chat")
    return token, chat_id


def send_report(text: str) -> bool:
    token, chat_id = _telegram_credentials()
    body = urllib.parse.urlencode(
        {"chat_id": chat_id, "text": text, "disable_web_page_preview": "true"}
    ).encode("utf-8")
    connection = http.client.HTTPSConnection(TELEGRAM_HOST, timeout=20)
    try:
        connection.request(
            "POST",
            f"/bot{token}/sendMessage",
            body=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        response = connection.getresponse()
        payload = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError, http.client.HTTPException):
        return False
    finally:
        connection.close()
    return 200 <= response.status < 300 and isinstance(payload, dict) and payload.get("ok") is True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--send", action="store_true")
    parser.add_argument("--date", default="")
    args = parser.parse_args()

    code_root = Path(
        os.environ.get("BOTA_CODE_ROOT") or os.environ.get("BOTA_ROOT") or str(Path.home() / "BotA")
    ).expanduser().resolve()
    mutable_root = Path(os.environ.get("BOTA_MUTABLE_ROOT", str(code_root))).expanduser().resolve()

    for env_file in (
        code_root / ".env",
        code_root / ".env.runtime",
        code_root / "config" / "signal.env",
        code_root / "config" / "tele.env",
    ):
        _load_env_file(env_file)

    day = args.date or os.environ.get("SUMMARY_DATE") or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    alerts = read_alerts(mutable_root / "logs" / "alerts.csv", day)
    events = read_pipeline_events(mutable_root / "logs" / "pipeline_events.jsonl", day)
    health = _health(mutable_root)
    report = build_report(
        day=day, alerts=alerts, events=events, health=health,
        shadow_directory=Path("/var/lib/bota-overlap-shadow"),
    )
    print(report)

    if not args.send or os.environ.get("DAILY_SUMMARY_SEND", "1") == "0":
        print("TELEGRAM_SEND=SKIPPED")
        return 0

    try:
        ok = send_report(report)
    except ValueError:
        ok = False
    print("TELEGRAM_SEND=PASS" if ok else "TELEGRAM_SEND=FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
