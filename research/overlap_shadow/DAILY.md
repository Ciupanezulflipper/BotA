# Daily shadow comparison on bota-r5-01

This optional timer is separate from the offline CSV command. A merge alone
does not install or activate it. Keep the existing BotA release and service
untouched. No Telegram, trade execution, database writes or ChatGPT tasks.

## Evidence and limits

The closer reported zero active positions at 2026-12-17 18:00:01 UTC.
The first read-only check after that boundary returned no matching rows.
Each run reads the signals table from that fixed start, including earlier
positions still active or closed at or after the boundary. Any earlier
position in the response invalidates the starting assumption and stops the run.
This assumes a dedicated BotA signals dataset, as in the existing closer.
Reconcile coverage with watcher and closer records before interpreting results.
A database snapshot cannot prove who wrote a signal or detect every missing
or backdated row. No single-producer or broker-demo gate is satisfied here.

At 00:07 UTC the timer requests a cumulative snapshot, including the first
minutes of the new UTC day. A missed timer can run on boot. The first
successful capture per UTC date wins. Never sum successive snapshots.
The previous report is checked for disappeared rows, changes to identity
or opening time and corrections to terminal results. Ties, bad times,
incomplete responses and more than 1,000 rows require review. Fix the
cause before retrying. Never trim history to fit the limit.

Reports under /var/lib/bota-overlap-shadow/YYYY-MM-DD.json contain private
signal rows and the comparison from README.md. Zero rows produce no_signals.
Gross pips assume zero costs. A cluster count is not an independence test.
Review completed clusters manually, exclude cancellations without trades
and reconcile actual costs before any performance conclusion. Stop and
review retention at the 30 independent opportunity checkpoint. There is
no automatic deletion, alert delivery or automatic promotion.

## Operator procedure after founder approval

Use a clean checkout of the reviewed merge commit. The dedicated directory
below must be new. Run as root on the intended host. The service runs as
bota and reads only the named Supabase key setting from the existing
delivery file. That credential has broader privileges than this GET needs.
No key is copied or placed on a command line. The code fixes the HTTPS
host, does not follow redirects and never logs response bodies.

First verify the isolated package and install the inactive units.

```sh
set -eu
test "$(hostname -s)" = bota-r5-01
test ! -e /opt/bota-overlap-shadow
test ! -e /etc/systemd/system/bota-overlap-shadow.service
test ! -e /etc/systemd/system/bota-overlap-shadow.timer
/usr/bin/python3 -B -m unittest research.overlap_shadow.test_compare research.overlap_shadow.test_daily
src=research/overlap_shadow
dst=/opt/bota-overlap-shadow/research/overlap_shadow
install -d -m 0755 "$dst"
install -m 0644 "$src"/__init__.py "$src"/compare.py "$src"/open_exposure.py "$src"/daily.py "$dst/"
systemd-analyze verify "$src"/bota-overlap-shadow.service "$src"/bota-overlap-shadow.timer
install -m 0644 "$src"/bota-overlap-shadow.service "$src"/bota-overlap-shadow.timer /etc/systemd/system/
systemctl daemon-reload
systemctl start bota-overlap-shadow.service
systemctl show bota-overlap-shadow.service -p Result -p ExecMainStatus
stat -c '%a %U %n' /var/lib/bota-overlap-shadow/*.json
```

Confirm success, a private 0600 report owned by bota and the expected
snapshot state before enabling the timer. The first run may consume the
current date's capture. Check the next scheduled UTC time.

```sh
systemctl enable --now bota-overlap-shadow.timer
systemctl list-timers bota-overlap-shadow.timer
journalctl -u bota-overlap-shadow.service -n 10 --no-pager
```

For rollback, disable scheduling and stop only this study. Preserve its
evidence. Do not restart bota.service or switch /opt/bota/current.

```sh
systemctl disable --now bota-overlap-shadow.timer
systemctl stop bota-overlap-shadow.service
```
