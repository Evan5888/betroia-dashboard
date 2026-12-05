#!/usr/bin/env python3
"""Upsert daily base fields into private/data/data.json (plaintext, gitignored).

Usage:
  python3 tools/add_day.py day.json            # one row object, a list of rows, or {"rows":[...]}
  python3 tools/add_day.py day.csv             # flat CSV, one row per date, dotted column paths (see README)
  python3 tools/add_day.py --snapshot snap.json   # replace the period snapshot (去重人数 / 分群留存对比)
  python3 tools/add_day.py --check             # validate the whole data file only

Merge rule: rows are matched by "date". Keys present in the input overwrite; keys that are null/empty in
the input NEVER overwrite an existing value (so partial back-fill rows for retention are safe).
New dates must supply every required base field.
"""
import sys, json, csv, re, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / 'private' / 'data' / 'data.json'

REQUIRED = ['reg','act','dep','fd','depAmt','wd','wdN','bet','betN','ggr','bonus','fdAmt','oldN','oldAct','fdBonus','fdBet','comm','fdGGRr','oldGGRr','fdCost']
OPTIONAL = ['okRate','ltv7','ltv14','ltv30','bonusCredit','redeem','ndN','ndAmt','nd1Amt','nd1N']            # ltv 在图表中按有无显示；bonusCredit/redeem 为历史残留，页面不再展示（无彩金钱包）
RET_KEYS = ['l2','d2','l3','d3','l7','d7','l30','d30']
VIP_LEVELS = [str(i) for i in range(1, 13)]

def load():
    return json.loads(DATA.read_text('utf-8'))

def save(d):
    d['days'].sort(key=lambda r: r['date'])
    d['meta']['updated_at'] = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    d['meta']['data_through'] = d['days'][-1]['date']   # 页面显示的“数据更新至”
    DATA.write_text(json.dumps(d, ensure_ascii=False, separators=(',', ':')), 'utf-8')

def num(v):
    if v is None: return None
    if isinstance(v, (int, float)): return v
    v = str(v).strip().replace(',', '')
    if v == '' or v.lower() in ('null', 'none', 'nan'): return None
    f = float(v)
    return int(f) if f.is_integer() and '.' not in v else f

def unflatten(flat):
    out = {}
    for k, v in flat.items():
        if k == 'date': out['date'] = v.strip(); continue
        parts = k.split('.')
        cur = out
        for p in parts[:-1]:
            cur = cur.setdefault(p, {})
        cur[parts[-1]] = num(v)
    if isinstance(out.get('fdRe'), dict):     # fdRe.1..fdRe.7 -> list of 7
        out['fdRe'] = [out['fdRe'].get(str(i)) for i in range(1, 8)]
    return out

def merge(dst, src):
    for k, v in src.items():
        if v is None: continue
        if isinstance(v, dict):
            merge(dst.setdefault(k, {}), v)
        elif isinstance(v, list):
            old = dst.get(k) or [None] * len(v)
            dst[k] = [n if n is not None else (old[i] if i < len(old) else None) for i, n in enumerate(v)]
        else:
            dst[k] = v

def check(d):
    errs, warns = [], []
    dates = [r['date'] for r in d['days']]
    if len(set(dates)) != len(dates): errs.append('duplicate dates')
    prev = None
    for r in d['days']:
        dt = datetime.date.fromisoformat(r['date'])
        if prev and (dt - prev).days != 1: warns.append(f"gap before {r['date']}")
        prev = dt
        # Days with game+vip are full daily exports; earlier history days only have 01/14/15 fields.
        full = bool(r.get('game')) and bool(r.get('vip'))
        need = REQUIRED if full else [k for k in REQUIRED if k != 'fdBet']
        miss = [k for k in need if r.get(k) is None]
        if miss: errs.append(f"{r['date']}: missing {miss}")
        if full:
            for c in d['game_cats']:
                if not r.get('game', {}).get(c): errs.append(f"{r['date']}: missing game {c}")
            for l in VIP_LEVELS:
                if not r.get('vip', {}).get(l): errs.append(f"{r['date']}: missing vip {l}")
        elif r.get('game') or r.get('vip'):
            errs.append(f"{r['date']}: partial game/vip (need both or neither)")
        bt = r.get('bonus_by_type', {})
        names = {t['name'] for t in d['bonus_types']}
        for t in bt:
            if t not in names: errs.append(f"{r['date']}: bonus type not in catalog: {t}")
        sm = sum(v.get('amt', 0) or 0 for v in bt.values())
        if r.get('bonus') and abs(sm - r['bonus']) > max(50, 0.001 * r['bonus']):
            warns.append(f"{r['date']}: sum(bonus_by_type)={sm:.2f} vs bonus={r['bonus']}")
    return errs, warns

def read_rows(path):
    p = Path(path)
    if p.suffix.lower() == '.csv':
        with open(p, encoding='utf-8-sig', newline='') as f:
            return [unflatten(r) for r in csv.DictReader(f)]
    j = json.loads(p.read_text('utf-8'))
    if isinstance(j, dict) and 'rows' in j: j = j['rows']
    return j if isinstance(j, list) else [j]

def main():
    a = sys.argv[1:]
    if not a: sys.exit(__doc__)
    d = load()
    if a[0] == '--check':
        pass
    elif a[0] == '--snapshot':
        d['snapshot'] = json.loads(Path(a[1]).read_text('utf-8'))
    else:
        known = {t['name'] for t in d['bonus_types']}
        for row in read_rows(a[0]):
            date = row['date']; datetime.date.fromisoformat(date)
            for t in (row.get('bonus_by_type') or {}):      # unseen 彩金类型 -> add to catalog (category must be supplied)
                if t not in known:
                    cat = (row.get('new_bonus_types') or {}).get(t)
                    if not cat: sys.exit(f"unknown bonus type '{t}': add \"new_bonus_types\": {{\"{t}\": \"<分类>\"}} to the row")
                    d['bonus_types'].append({'name': t, 'cat': cat}); known.add(t)
                    if cat not in d['bonus_cat_order']: d['bonus_cat_order'].append(cat)
            row.pop('new_bonus_types', None)
            cur = next((r for r in d['days'] if r['date'] == date), None)
            if cur is None:
                cur = {'date': date}; d['days'].append(cur)
            merge(cur, row)
    errs, warns = check(d)
    for w in warns: print('WARN', w)
    if errs:
        for e in errs: print('ERROR', e)
        sys.exit('validation failed; data file NOT written')
    if a[0] != '--check':
        save(d); print('ok: %d days, %s .. %s' % (len(d['days']), d['days'][0]['date'], d['days'][-1]['date']))
    else:
        print('valid:', len(d['days']), 'days')

if __name__ == '__main__':
    main()
