#!/usr/bin/env python3
"""赠送人数 (file 18) helper — detect and backfill missing 去重赠送人数 windows without needing the CSV exports.
赠送人数 is a cross-activity de-duplicated count, so it can't be summed from days: the board shows it only for a date range that
EXACTLY matches a window queried from the config backend (奖励发放记录). Every time data_through moves to a new day D, the windows
ending at D must be queried too, otherwise 7日/14日/30日 (and the default range) show 「—」.

  python3 tools/recipients.py check [--days N]      list missing windows for the latest N data days (default 1); exit 1 if any is missing
  python3 tools/recipients.py args  [--days N]      print the node arguments (from:to ...) for private/query_bonus_recipients.js covering the missing windows
  python3 tools/recipients.py merge <RESULT-file-or-18.json>   validate + merge into private/data/data.json (existing values are kept), then run tools/publish.sh
"""
import json, sys, re, datetime, pathlib
ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / 'private' / 'data' / 'data.json'
D = datetime.date.fromisoformat
def need(day):
    L = D(day); f = lambda a, b: f'{(L - datetime.timedelta(days=a)).isoformat()}..{(L - datetime.timedelta(days=b)).isoformat()}'
    return {f(0, 0): '当天', f(6, 0): '最近7天', f(13, 7): '再前7天', f(13, 0): '最近14天', f(27, 14): '再前14天', f(29, 0): '最近30天', f(59, 30): '再前30天'}
def load(): return json.loads(DATA.read_text('utf-8'))
def missing(d, days=2):
    dates = [x['date'] for x in d['days']][-days:]; bu = d.get('bonus_users', {}); out = []
    for day in dates:
        for k, lab in need(day).items():
            if k not in bu: out.append((day, k, lab))
    return out
def main():
    a = sys.argv[1:]; cmd = a[0] if a else 'check'
    days = int(a[a.index('--days') + 1]) if '--days' in a else 1
    d = load()
    if cmd in ('check', 'args'):
        m = missing(d, days)
        if cmd == 'args': print(' '.join(k.replace('..', ':') for _, k, _ in m)); return 0
        for day, k, lab in m: print(f'MISSING_18 data day {day}: {lab} {k}')
        print('赠送人数 windows complete' if not m else f'赠送人数未更新：{len(m)} 个窗口缺失（运行 backfill：query_bonus_recipients.js + recipients.py merge）')
        return 1 if m else 0
    if cmd == 'merge':
        raw = pathlib.Path(a[1]).read_bytes(); txt = raw.decode('utf-16' if raw[:2] in (b'\xff\xfe', b'\xfe\xff') else 'utf-8-sig'); mt = re.search(r'RESULT (\{.*\})', txt); wins = json.loads(mt.group(1) if mt else txt)['windows']
        last = d['days'][-1]['date']; bu = d.setdefault('bonus_users', {}); added, bad = [], []
        for w in wins:
            f, t, u, g = w.get('from'), w.get('to'), w.get('users'), w.get('grants')
            if not (f and t and f <= t <= last) or not isinstance(u, int) or u <= 0 or (g is not None and u > g): bad.append(w); continue
            k = f'{f}..{t}'
            if k not in bu: bu[k] = u; added.append(k)
        if bad: print('REJECTED', bad); return 2
        cut = (D(last) - datetime.timedelta(days=45)).isoformat()
        for k in [k for k in bu if k.split('..')[0] != k.split('..')[1] and k.split('..')[1] < cut]: bu.pop(k)
        DATA.write_text(json.dumps(d, ensure_ascii=False, separators=(',', ':')), 'utf-8')
        print('added', len(added), added); return 0
    print(__doc__); return 2
sys.exit(main())
