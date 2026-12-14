#!/usr/bin/env python3
"""Merge a 01 + 14 + 15 history folder into private/data/data.json.

  python3 tools/merge_history.py /workspace/dash-raw/history-20260626-20261203

Only fields backed by these three reports are written for dates that are not
already a full daily export (no game/vip). Existing full days are left unchanged
except that newly seen 彩金类型 are added to the catalog and back-filled as 0.
Dates outside the history folder are untouched. Does not invent 02-08/17 fields.
Does not publish.

Reconciliation is printed first. Unexpected mismatches abort the write
(the known latest-day 01 vs 14/15 lag, and sub-cent 14 vs 15 rounding, are reported but allowed).
"""
import sys, os, json, glob, datetime, shutil
from pathlib import Path
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import raw_to_days as R
import add_day

OPENED = '2026-06-26'
LAUNCHED = '2026-08-14'   # 正式上线日（Evan 2026-12-14）；opened_on = 测试开始日
KEEP_CATS = {'赠送类', '佣金类'}
# Latest-day platform (01) vs 14/15 lag already accepted on 2026-12-03.
LAG_CAP = 50.0  # MXN, same cap as --allow-bonus-mismatch

def num(s):
    return R.num(s)

def load_csv(path):
    for enc in ('utf-8-sig', 'gbk', 'gb18030'):
        try:
            return pd.read_csv(path, encoding=enc, dtype=str, keep_default_na=False)
        except UnicodeDecodeError:
            continue
    sys.exit(f'ERROR: cannot decode {path}')

def load_parts(files, cols, name):
    parts, tots = [], []
    for f in files:
        x = load_csv(f)
        miss = [c for c in cols if c not in x.columns]
        if miss:
            sys.exit(f'ERROR {Path(f).name}: missing {miss}')
        x, xt = R.split_total(x)
        parts.append(x)
        if not xt.empty:
            tots.append(xt)
    if not parts:
        sys.exit(f'ERROR: no {name} files')
    df = pd.concat(parts, ignore_index=True)
    dups = df[df['日期'].duplicated()]['日期'].unique().tolist() if name == '14' else []
    if name == '14' and dups:
        sys.exit(f'ERROR 14 date overlap: {dups[:8]}')
    if name == '15':
        # drop 总计 type rows just in case
        if '彩金类型.名称' in df.columns:
            df = df[~df['彩金类型.名称'].astype(str).isin(R.TOTAL_LABELS)]
        key = ['日期', '彩金类型.名称'] if '彩金类型.名称' in df.columns else ['日期']
        if df.duplicated(key).any():
            sys.exit(f'ERROR 15 duplicate {key}: {df[df.duplicated(key)][key].head().to_dict()}')
    skip = ('日期', '彩金类型.名称', '彩金类型.ID', '账变类型-彩金')
    df = R.numify(df, skip=tuple(c for c in skip if c in df.columns))
    df = df.sort_values('日期').reset_index(drop=True)
    tot = pd.concat(tots, ignore_index=True) if tots else pd.DataFrame()
    return df, tot

def main():
    if len(sys.argv) < 2 or not os.path.isdir(sys.argv[1]):
        sys.exit('usage: merge_history.py <history_dir>')
    raw = Path(sys.argv[1])
    f01 = list(raw.glob('01_*.csv'))
    if len(f01) != 1:
        sys.exit(f'ERROR: need exactly one 01_*.csv, got {len(f01)}')
    p = load_csv(f01[0])
    need = ['日期','注册人数','活跃人数','充值人数','首充人数','充值金额','提现金额','提现人数',
            '投注金额','投注人数','公司输赢','总赠送金额','首充金额','首充赠送金额（不含彩金兑入）',
            '老用户充值人数','老用户活跃人数','首充盈亏率','老用户盈亏率','首充成本']
    miss = [c for c in need if c not in p.columns]
    if miss:
        sys.exit(f'ERROR 01 missing {miss}')
    p, pt = R.split_total(p)
    p = R.numify(p, skip=('日期',)).sort_values('日期').reset_index(drop=True)
    DATES = list(p['日期'])
    if len(set(DATES)) != len(DATES):
        sys.exit('ERROR 01: duplicate dates')
    exp, d0, d1 = [], datetime.date.fromisoformat(DATES[0]), datetime.date.fromisoformat(DATES[-1])
    d = d0
    while d <= d1:
        exp.append(d.isoformat()); d += datetime.timedelta(days=1)
    if DATES != exp:
        sys.exit(f'ERROR 01 dates not continuous {DATES[0]}..{DATES[-1]} missing {sorted(set(exp)-set(DATES))[:8]}')

    f14 = sorted(raw.glob('14_*.csv'))
    bd, bdt = load_parts(f14, ['日期','总赠送金额','佣金赠送金额','彩金赠送金额','彩金兑入金额','充值金额'], '14')
    if list(bd['日期']) != DATES:
        sys.exit(f'ERROR 14 dates != 01: missing {sorted(set(DATES)-set(bd["日期"]))[:8]} extra {sorted(set(bd["日期"])-set(DATES))[:8]}')

    f15 = sorted(list(raw.glob('15_*.csv')) + list(raw.glob('16_*.csv')))
    bx, _ = load_parts(f15, ['日期','彩金类型.名称','总赠送金额','总赠送人数(赠送+佣金)'], '15')

    p = p.set_index('日期')
    bd = bd.set_index('日期')
    s15 = bx.groupby('日期')['总赠送金额'].sum()

    # ----- reconcile -----
    report = []
    def pr(*a):
        line = ' '.join(str(x) for x in a)
        report.append(line); print(line)

    tot01 = float(p['充值金额'].sum()); tot14d = float(bd['充值金额'].sum())
    tot01b = float(p['总赠送金额'].sum()); tot14b = float(bd['总赠送金额'].sum()); tot15b = float(bx['总赠送金额'].sum())
    official = None
    if not pt.empty:
        official = R.num(pt.iloc[0]['充值金额'])
    pr('窗口', DATES[0], '..', DATES[-1], '共', len(DATES), '天')
    pr('01 充值合计', f'{tot01:,.3f}', '14 充值合计', f'{tot14d:,.3f}', '差', f'{tot01-tot14d:,.3f}')
    if official is not None:
        pr('01 总计行 充值', f'{official:,.3f}', '与日加总差', f'{tot01-official:,.3f}')
    pr('01 总赠送合计', f'{tot01b:,.3f}', '14 总赠送合计', f'{tot14b:,.3f}', '15 明细加总', f'{tot15b:,.3f}')
    pr('01−14 赠送', f'{tot01b-tot14b:,.3f}', '14−15 赠送', f'{tot14b-tot15b:,.3f}')
    pr('开盘以来 总赠送充值比', f'{tot14b/tot14d*100:.4f}%' if tot14d else '—')

    m_dep, m_bon, m_1514 = [], [], []
    tiny15 = []
    for d in DATES:
        a, b = float(p.loc[d, '充值金额']), float(bd.loc[d, '充值金额'])
        if abs(a - b) > 0.01:
            m_dep.append((d, a, b, a - b))
        a, b = float(p.loc[d, '总赠送金额']), float(bd.loc[d, '总赠送金额'])
        c = float(s15.get(d, 0) or 0)
        if abs(a - b) > 0.01:
            m_bon.append((d, a, b, a - b))
        if abs(b - c) > 0.01:
            m_1514.append((d, b, c, b - c))
        elif abs(b - c) > 1e-9:
            tiny15.append((d, b, c, b - c))

    pr('01 vs 14 充值 差额>0.01 的天数', len(m_dep))
    for x in m_dep:
        pr('  充值', x[0], f'01={x[1]:,.3f}', f'14={x[2]:,.3f}', f'差={x[3]:,.3f}')
    pr('01 vs 14 总赠送 差额>0.01 的天数', len(m_bon))
    for x in m_bon:
        pr('  赠送 01vs14', x[0], f'01={x[1]:,.3f}', f'14={x[2]:,.3f}', f'差={x[3]:,.3f}')
    pr('14 vs 15 总赠送 差额>0.01 的天数', len(m_1514))
    for x in m_1514:
        pr('  赠送 14vs15', x[0], f'14={x[1]:,.3f}', f'15={x[2]:,.3f}', f'差={x[3]:,.3f}')
    pr('14 vs 15 不足 0.01 的日差（明细四舍五入）', len(tiny15),
       '加总', f'{sum(x[3] for x in tiny15):,.3f}',
       '最大单日', f'{max((abs(x[3]) for x in tiny15), default=0):,.3f}')

    # abort on unexpected mismatches
    fatal = []
    for d, a, b, diff in m_dep:
        fatal.append(f'01 vs 14 充值 {d}: {diff:,.3f}')
    last = DATES[-1]
    for d, a, b, diff in m_bon:
        cap = max(LAG_CAP, abs(b) * 1e-4)
        if d == last and abs(diff) <= cap:
            pr(f'允许: 最后一天 {d} 01 vs 14 总赠送差 {diff:,.3f}（平台报表同步延迟，上限 {cap:,.1f}）')
        else:
            fatal.append(f'01 vs 14 总赠送 {d}: {diff:,.3f}')
    for d, a, b, diff in m_1514:
        fatal.append(f'14 vs 15 总赠送 {d}: {diff:,.3f}')
    if fatal:
        for e in fatal:
            print('ERROR', e)
        sys.exit('merge_history: unexpected mismatch, data file NOT written')

    first_dep = next((d for d in DATES if p.loc[d, '充值金额'] > 0), None)
    first_bon = next((d for d in DATES if p.loc[d, '总赠送金额'] > 0), None)
    pr('首个充值日', first_dep, '首个赠送日', first_bon)
    pr('15 无明细的日期（按 0 处理）', sorted(set(DATES) - set(bx['日期'].unique())))

    # types to keep — storage keys are 彩金类型.名称; same ID uses the latest ledger name
    if '账变类型-彩金' in bx.columns:
        keep = bx[bx['账变类型-彩金'].isin(KEEP_CATS)].copy()
    else:
        keep = bx.copy()
    id_to_name, aliases = R.latest_type_names(keep)
    for i, ns in aliases:
        pr(f'注意: 彩金类型.ID {i} 出现多个名称 {ns}，已采用最新后台名称「{id_to_name[i]}」')
    keep = keep.copy()
    keep['_id'] = keep['彩金类型.ID'].astype(str).str.strip()
    keep['_name'] = keep['_id'].map(id_to_name).fillna(keep['彩金类型.名称'].astype(str).str.strip())
    amt_by = keep.groupby('_name')['总赠送金额'].sum()
    types = [t for t, v in amt_by.items() if abs(v) > 0]
    types.sort(key=lambda t: -abs(amt_by[t]))
    pr('纳入活动的彩金类型', len(types), types)

    # ----- merge into data.json -----
    if not add_day.DATA.exists():
        sys.exit('ERROR: private/data/data.json 不存在')
    data = add_day.load()
    bak_dir = add_day.DATA.parent / 'backup'
    bak_dir.mkdir(parents=True, exist_ok=True)
    bak = bak_dir / f'data.pre-history.{datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")}.json'
    shutil.copy2(add_day.DATA, bak)
    pr('已备份', bak)

    # catalog: attach IDs and follow the latest backend name
    for i, old, newn in R.apply_backend_type_names(data, id_to_name):
        pr(f'彩金类型.ID {i} 后台名称已更新：{old} → {newn}')
    name_to_id = {n: i for i, n in id_to_name.items()}
    names = {t['name'] for t in data['bonus_types']}
    for t in types:
        if t not in names:
            cat = R.OVERRIDE.get(t, R.categorize(t))
            rec = {'name': t, 'cat': cat}
            if t in name_to_id:
                rec['id'] = str(name_to_id[t])
            data['bonus_types'].append(rec)
            names.add(t)
            pr(f'新增彩金类型: {t} → {cat}')
    # back-fill 0 on existing days
    for row in data['days']:
        bt = row.setdefault('bonus_by_type', {})
        for t in types:
            bt.setdefault(t, {'amt': 0, 'n': 0})

    bdi = bd
    BAMT, BN = {}, {}
    for t in types:
        s = keep[keep['_name'] == t].set_index('日期').reindex(DATES)
        BAMT[t] = R.arr(s['总赠送金额'].fillna(0))
        BN[t] = R.arr(s['总赠送人数(赠送+佣金)'].fillna(0), 0)

    def cell(series, nd=2):
        return R.arr(series, nd)

    P = {
        'reg': cell(p['注册人数'], 0), 'act': cell(p['活跃人数'], 0), 'dep': cell(p['充值人数'], 0),
        'fd': cell(p['首充人数'], 0), 'depAmt': cell(p['充值金额']), 'wd': cell(p['提现金额']),
        'wdN': cell(p['提现人数'], 0), 'bet': cell(p['投注金额']), 'betN': cell(p['投注人数'], 0),
        'ggr': cell(p['公司输赢']), 'bonus': cell(p['总赠送金额']),
        'fdAmt': cell(p['首充金额']), 'fdBonus': cell(p['首充赠送金额（不含彩金兑入）']),
        'oldN': cell(p['老用户充值人数'], 0), 'oldAct': cell(p['老用户活跃人数'], 0),
        'fdGGRr': cell(p['首充盈亏率'] * 100), 'oldGGRr': cell(p['老用户盈亏率'] * 100),
        'fdCost': cell(p['首充成本']),
        'comm': cell(bdi['佣金赠送金额']),
    }

    by = {r['date']: r for r in data['days']}
    added = 0
    for i, d in enumerate(DATES):
        cur = by.get(d)
        full = cur is not None and cur.get('game') and cur.get('vip')
        if full:
            continue
        row = {'date': d}
        for k, arr in P.items():
            row[k] = arr[i]
        row['bonus_by_type'] = {t: {'amt': BAMT[t][i], 'n': BN[t][i]} for t in types}
        row = R.compact(row)
        if cur is None:
            cur = {'date': d}
            data['days'].append(cur)
            by[d] = cur
            added += 1
        add_day.merge(cur, row)

    data['days'].sort(key=lambda r: r['date'])
    meta = data.setdefault('meta', {})
    meta['opened_on'] = OPENED
    meta['launched_on'] = LAUNCHED
    # do not bump data_through / updated_at here except via save()

    try:
        import classify_bonus
        results, sp = classify_bonus.apply(data)
        n_u = sum(1 for r in results if r['uncertain'])
        pr(f'活动生命周期已分类（{sp or "无 data.js"}），{n_u} 个待确认')
    except Exception as ex:
        pr(f'WARN 活动生命周期分类失败：{ex}')
    errs, warns = add_day.check(data)
    for w in warns:
        pr('WARN', w)
    if errs:
        for e in errs:
            print('ERROR', e)
        sys.exit('merge_history: validation failed, data file NOT written (backup kept)')

    add_day.save(data)
    pr(f'已写入: 新增 {added} 天，数据文件共 {len(data["days"])} 天，{data["days"][0]["date"]} .. {data["days"][-1]["date"]}')
    # verify overlap with previous full days still has game
    nfull = sum(1 for r in data['days'] if r.get('game') and r.get('vip'))
    npartial = len(data['days']) - nfull
    pr(f'完整日报（含游戏/VIP/留存）{nfull} 天，仅 01/14/15 的历史 {npartial} 天')

    out = Path('/workspace/dash-preview/v3_reconcile.txt')
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text('\n'.join(report) + '\n', 'utf-8')

if __name__ == '__main__':
    main()
