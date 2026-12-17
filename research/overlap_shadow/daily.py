"""One private snapshot for the prospective BotA study. No runtime imports."""
import http.client
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import shlex
import sys
import tempfile
from urllib.parse import urlencode

from .compare import compare, instant

START = "2026-12-17T18:00:01Z"
HOST = "ozgkeslgjqbqfewojnmr.supabase.co"
FIELDS = ("id", "pair", "direction", "timeframe", "entry_price", "stop_loss",
          "take_profit", "created_at", "status", "closed_at", "result_pips")
STORE = Path("/var/lib/bota-overlap-shadow")
ENV = Path("/etc/bota/live-delivery.env")


class Incomplete(Exception):
    """Only fixed messages may be logged."""


def service_key(path):
    # Never source this file or inherit Telegram settings.
    for line in path.read_text().splitlines():
        name, sep, raw = line.strip().removeprefix("export ").partition("=")
        if sep and name == "SUPABASE_SERVICE_KEY":
            parts = shlex.split(raw, comments=True)
            if len(parts) == 1 and parts[0] and parts[0].isprintable():
                return parts[0]
    raise Incomplete("service key unavailable")


def fetch():
    # One database snapshot, including any earlier position crossing the start.
    query = urlencode({
        "select": ",".join(FIELDS),
        "or": f"(created_at.gte.{START},closed_at.gte.{START},status.eq.ACTIVE)",
        "order": "created_at.asc,id.asc",
    })
    key = service_key(ENV)
    client = http.client.HTTPSConnection(HOST, timeout=15)
    try:
        client.request("GET", "/rest/v1/signals?" + query, headers={
            "apikey": key, "Authorization": "Bearer " + key,
            "Prefer": "count=exact", "Range": "0-999",
        })
        response = client.getresponse()
        if response.status != 200:
            raise Incomplete("request failed or partial")
        rows = json.loads(response.read())
        if not isinstance(rows, list):
            raise Incomplete("unexpected response")
        expected = f"0-{len(rows)-1}/{len(rows)}" if rows else "*/0"
        if response.getheader("Content-Range") != expected:
            raise Incomplete("missing count or truncated snapshot")
        if any(set(row) != set(FIELDS) for row in rows):
            raise Incomplete("unexpected columns")
        return rows
    finally:
        client.close()


def report(rows, now, prior=None):
    if now <= instant(START):
        raise Incomplete("study has not started")
    for row in rows:
        opened = instant(row["created_at"])
        if opened < instant(START):
            raise Incomplete("position crosses study start")
        if opened > now or (row["closed_at"] and instant(row["closed_at"]) > now):
            raise Incomplete("future timestamp")
        if row["status"] == "ACTIVE" and row["result_pips"] is not None:
            raise Incomplete("active signal has a result")
    if prior is not None:
        if prior["start"] != START or instant(prior["observed"]) > now:
            raise Incomplete("study boundary or clock changed")
        current = {row["id"]: row for row in rows}
        for old in prior["rows"]:
            fields = FIELDS[:8] if old["status"] == "ACTIVE" else FIELDS
            new = current.get(old["id"])
            if not new or any(old[k] != new[k] for k in fields):
                raise Incomplete("previous signal missing or revised")
    # Match the CSV comparator's decimal input even for JSON numeric pips.
    replay = [dict(row, result_pips=str(row["result_pips"]))
              if row["result_pips"] is not None else row for row in rows]
    return {
        "start": START, "observed": now.isoformat(), "rows": rows,
        "state": "provisional" if rows else "no_signals",
        "comparison": compare(replay) if rows else None,
    }


def save(rows, now, directory):
    day = now.date().isoformat()
    dest = directory / (day + ".json")
    previous = sorted(directory.glob("????-??-??.json"))
    prior = json.loads(previous[-1].read_text()) if previous else None
    result = report(rows, now, prior)
    if dest.exists():
        return "already captured"
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        path = Path(tmp) / "snapshot"
        with path.open("x") as stream:
            json.dump(result, stream, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(path, dest)
    return result["state"]


def main():
    os.umask(0o077)
    try:
        rows = fetch()
        print(save(rows, datetime.now(timezone.utc), STORE))
    except Incomplete as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception as exc:
        print("snapshot failed:", type(exc).__name__, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
