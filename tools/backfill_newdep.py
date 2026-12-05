#!/usr/bin/env python3
"""Backfill 新充用户 fields (ndN 新充人数, ndAmt 新充金额, nd1Amt 一级新充金额 from 01; nd1N 一级新充人数 from 05)
into private/data/data.json from older raw folders. Only fills days already in data.json; folders given later win.
  python3 tools/backfill_newdep.py <raw_dir> [<raw_dir> ...] [--dry-run]
"""
import sys
from pathlib import Path
import pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent))
import add_day
from raw_to_days import num

COLS = {'01_platform_report_MXN.csv': [('ndN', '新充人数', 0), ('ndAmt', '新充金额', 2), ('nd1Amt', '一级新充金额', 2)],
        '05_daily_market_overview_MXN.csv': [('nd1N', '一级新充人数', 0)]}

def main():
    a = sys.argv[1:]; dry = '--dry-run' in a; dirs = [x for x in a if not x.startswith('--')]
    if not dirs: sys.exit(__doc__)
    d = add_day.load(); by = {r['date']: r for r in d['days']}; got = {}
    for rd in dirs:
        for fn, cols in COLS.items():
            f = Path(rd) / fn
            if not f.exists(): continue
            df = pd.read_csv(f, encoding='utf-8-sig', dtype=str)
            for _, row in df.iterrows():
                dt = str(row['日期']).strip()
                if dt not in by: continue
                for k, col, nd in cols:
                    if col not in df.columns: continue
                    v = num(row[col])
                    if pd.isna(v): continue
                    by[dt][k] = int(round(v)) if nd == 0 else (int(round(v)) if abs(v) >= 1000 else round(float(v), 2))
                    got.setdefault(k, set()).add(dt)
    for k in ['ndN', 'ndAmt', 'nd1Amt', 'nd1N']:
        ds = sorted(got.get(k, ())); print(k, len(ds), (ds[0] + '..' + ds[-1]) if ds else '-')
    if not dry: add_day.save(d); print('written')

if __name__ == '__main__':
    main()
