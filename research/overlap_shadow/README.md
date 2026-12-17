# Compare BotA overlap decisions offline

Run from the repository root on Linux or WSL. This is a batch shadow study.
It never polls production, sends alerts or places trades. It replays the
same published signals twice using their recorded lifetimes and results.
The candidate in this folder is a byte-for-byte snapshot of
tools/open_exposure.py from f11a3ae2ba014c52a52dd9c0729155ec188f1923.
The test pins its digest. Only compare.py should be run for this study.
Its temporary state is discarded after every run.

## Input and procedure

Choose a prospective start with independently confirmed zero active signals.
Use a private, complete CSV snapshot of BotA M15 signals since that start.
Include open rows and all later closures. Re-export from the same start on
each run. Never concatenate snapshots or add successive reports together.
Check completeness against watcher and closer records. A missing row or a
delay between a recorded timestamp and the actual write can change admission.
Resolve timing discrepancies before counting that interval. API request logs
alone lack prices and outcomes. Keep private data and results outside Git.

Required header and synthetic example

```csv
id,pair,direction,timeframe,entry_price,stop_loss,take_profit,created_at,status,closed_at,result_pips
1,USDJPY,BUY,M15,160.10,160.00,160.30,2026-12-08T12:00:00Z,CLOSED,2026-12-08T13:00:00Z,20
2,USDJPY,BUY,M15,160.20,160.10,160.40,2026-12-08T12:15:00Z,CLOSED,2026-12-08T12:30:00Z,-10
```

Use ISO timestamps with offsets, unique IDs and one row per signal.
ACTIVE rows must have blank closed_at and result_pips. CANCELLED rows
need a closure time and zero or blank pips. Exclude watchlists.
Resolve same-slot ties involving an open using precise source timestamps.
The tool rejects unresolved ordering and replacement of a still-active slot.

```sh
python3 -m unittest research.overlap_shadow.test_compare
python3 -m research.overlap_shadow.compare /private/signals.csv
python3 -m research.overlap_shadow.compare /private/signals.csv --cost-pips 0.5
```

The example keeps 1 and blocks 2. Gross baseline is +10 pips and shadow
is +20. The optional fixed round-trip cost per closed signal is illustrative.
Default zero means gross only. Same-time closes form one drawdown step.
Drawdown measures realized pips in closure order. No floating losses,
position sizing, broker fills or account returns are modeled.

## Interpretation

An identical active setup under another ID is a retry, reported separately
from blocked entries. Removed gross gains and signed losses include both.
Only the original admission can release its slot. Pending outcomes are
excluded from performance. A completed cluster ends when all baseline
signals for that pair and direction have left ACTIVE, including cancellations.
Clusters can be correlated or have no trades. Review independence and exclude
cancellation-only clusters before assessing the proposed minimum of 30
independent completed opportunities. Do not treat this as broker demo evidence,
proof of profitability or verification of a single producer.
