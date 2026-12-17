"""Offline BotA overlap comparison from a complete signals CSV snapshot."""
import argparse
import csv
import json
from datetime import datetime, timezone
from decimal import Decimal
from tempfile import TemporaryDirectory

from . import open_exposure as gate


def instant(value):
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise ValueError("timestamps must include a UTC offset")
    return dt.astimezone(timezone.utc)


def number(value):
    result = Decimal(value)
    if not result.is_finite():
        raise ValueError("expected finite pips")
    return result


def events(rows):
    timeline = []
    ids = set()
    for row in rows:
        key = row["id"].strip()
        if not key or key in ids:
            raise ValueError("blank or duplicate signal id")
        ids.add(key)
        ident = gate.row_identity(row)
        start = instant(row["created_at"])
        timeline.append((start, key, "open", ident, None))
        status = row["status"]
        if status == "ACTIVE":
            if row["closed_at"] or row["result_pips"]:
                raise ValueError("inconsistent active signal")
            continue
        if status not in ("CLOSED", "CANCELLED"):
            raise ValueError("unexpected signal status")
        end = instant(row["closed_at"])
        if end <= start:
            raise ValueError("invalid or ambiguous signal interval")
        pips = number(row["result_pips"]) if status == "CLOSED" else None
        if status == "CANCELLED" and number(row["result_pips"] or "0"):
            raise ValueError("cancelled signal with nonzero result")
        timeline.append((end, key, status, ident, pips))
    if not ids:
        raise ValueError("empty snapshot")
    seen = {}
    for event in sorted(timeline):
        when, _, action, ident, _ = event
        slot = (when, ident["pair"], ident["direction"])
        if slot in seen and (seen[slot] == "open" or action == "open"):
            raise ValueError("ambiguous simultaneous events in one slot")
        seen[slot] = action
        yield event


def metrics(closes, cost):
    values = [value for _, value in closes]
    batches = {}
    equity = peak = drawdown = Decimal(0)
    wins = losses = 0
    for when, gross in closes:
        net = gross - cost
        wins += net > 0
        losses += net < 0
        batches[when] = batches.get(when, Decimal(0)) + net
    for batch in batches.values():
        equity += batch
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    return {
        "closed": len(values), "wins": wins, "losses": losses,
        "win_pct": round(100 * wins / len(values), 2) if values else None,
        "gross_pips": str(sum(values, Decimal(0))),
        "modeled_net_pips": str(equity),
        "mean_net_pips": str(round(equity / len(values), 4)) if values else None,
        "realized_drawdown_pips": str(drawdown),
    }


def compare(rows, cost="0"):
    cost = number(cost)
    if cost < 0:
        raise ValueError("negative cost")
    decisions, active, owners = {}, {}, {}
    baseline, shadow, excluded = [], [], []
    peak = kept_peak = 0
    slots = {}
    completed_clusters = 0
    with TemporaryDirectory(prefix="bota-shadow-") as root:
        for when, key, action, ident, pips in events(rows):
            slot = ident["pair"], ident["direction"]
            if action == "open":
                slots[slot] = slots.get(slot, 0) + 1
                token = gate.admit(root, ident, int(when.timestamp()))
                if token is None:
                    decision = "blocked"
                elif token in owners:
                    decision = "retry"
                else:
                    if slot in owners.values():
                        raise ValueError("hard expiry during active exposure")
                    decision = "keep"
                    owners[token] = slot
                decisions[key] = {"decision": decision, "status": "ACTIVE"}
                active[key] = token if decision == "keep" else None
                peak = max(peak, len(active))
                kept_peak = max(kept_peak, len(owners))
                continue

            slots[slot] -= 1
            completed_clusters += slots[slot] == 0
            token = active.pop(key)
            decisions[key]["status"] = action
            if token is not None:
                owners.pop(token)
                if not gate.release_closed(root, dict(ident, id=token, status=action)):
                    raise ValueError("slot replaced before closure, review hard expiry")
            if pips is not None:
                decisions[key]["gross_pips"] = str(pips)
                baseline.append((when, pips))
                if token is not None:
                    shadow.append((when, pips))
                else:
                    excluded.append(pips)

    return {
        "cost_pips_per_close": str(cost),
        "baseline": metrics(baseline, cost),
        "shadow": metrics(shadow, cost),
        "peak_active": {"baseline": peak, "shadow": kept_peak},
        "pending": len(active),
        "completed_overlap_clusters": completed_clusters,
        "blocked": sum(d["decision"] == "blocked" for d in decisions.values()),
        "retries": sum(d["decision"] == "retry" for d in decisions.values()),
        "removed_gains_pips": str(sum(p for p in excluded if p > 0)),
        "removed_losses_pips": str(sum(p for p in excluded if p < 0)),
        "signals": decisions,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot")
    parser.add_argument("--cost-pips", default="0")
    args = parser.parse_args()
    with open(args.snapshot, encoding="utf-8-sig", newline="") as stream:
        result = compare(csv.DictReader(stream), args.cost_pips)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
