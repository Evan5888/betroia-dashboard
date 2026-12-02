#!/usr/bin/env python3
"""Print (and optionally write as manifest.json) the export window for today's run.
Window = last 31 Mexico days (UTC-6) ending YESTERDAY; snapshot = last 30 of them.
  python3 tools/window.py [--out RAW_DIR] [--days 31] [--snapshot-days 30]
"""
import sys, json, datetime
from pathlib import Path
a = sys.argv[1:]
arg = lambda k, d: a[a.index(k) + 1] if k in a else d
days, sdays = int(arg('--days', 31)), int(arg('--snapshot-days', 30))
today_mx = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=6)).date()
to = today_mx - datetime.timedelta(days=1)
m = {'window_from': (to - datetime.timedelta(days=days - 1)).isoformat(), 'window_to': to.isoformat(),
     'snapshot_from': (to - datetime.timedelta(days=sdays - 1)).isoformat(), 'snapshot_to': to.isoformat(), 'currency': 'MXN', 'tz': 'UTC-6'}
mid = datetime.date.fromisoformat(m['window_from']) + datetime.timedelta(days=15)
m['bonus_detail_part1'] = [m['window_from'], (mid - datetime.timedelta(days=1)).isoformat()]
m['bonus_detail_part2'] = [mid.isoformat(), m['window_to']]
print(json.dumps(m, ensure_ascii=False, indent=2))
if '--out' in a:
    out = Path(arg('--out', '.')); out.mkdir(parents=True, exist_ok=True)
    (out / 'manifest.json').write_text(json.dumps(m, ensure_ascii=False, indent=2))
