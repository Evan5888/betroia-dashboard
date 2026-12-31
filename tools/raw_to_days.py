#!/usr/bin/env python3
"""Turn a folder of the 17 data-backend CSV exports into rows of private/data/data.json.

  python3 tools/raw_to_days.py <raw_dir> [--data PATH] [--dry-run] [--allow-today] [--allow-gap] [--no-snapshot] [--allow-bonus-mismatch]

Expected files in <raw_dir> (see private/EXPORT_RUNBOOK.md):
  01_platform_report_MXN.csv             06..12_retention_dapan_<cohort>.csv   (register, firstdeposit, depositors,
  02_recharge_report_MXN.csv                tier1_firstdeposit, non_tier1_firstdeposit, login, bet)
  03_daily_first_deposit_MXN.csv         13_bonus_report_total_by_type_MXN.csv
  04_vip_report_MXN.csv                  14_bonus_report_daily_MXN.csv
  05_daily_market_overview_MXN.csv       15_/16_bonus_detail_by_type_daily_MXN*.csv  (one or more parts)
  17_daily_game_category_MXN.csv         manifest.json (optional): window_from/window_to/snapshot_from/snapshot_to/currency
  19_game_vendor_daily_MXN*.csv (optional): 游戏报表-详情（日期 × 游戏厂商 × 游戏）→ 每日各厂商 投注金额/公司输赢（厂商分类）。
     Missing or not reconciling with 17 -> warning only; 厂商分类 keeps its old days and everything else updates as usual.

The window = the dates in 01 (any length). Every date-based report must cover exactly those dates.
Rows for the window are upserted (existing dates are refreshed, so retention / 复充 / LTV that matured since the
last run are back-filled); dates outside the window are untouched. Parsing, rounding and maturity rules are the
same as the original build_dashboard.py, so the result is identical for the same CSVs.
Nothing is written unless every check passes.
--allow-bonus-mismatch (or env ALLOW_BONUS_MISMATCH=1) is off by default; when set, only a tiny
platform-report (01) vs 14/16 总赠送金额 lag on the latest day is downgraded to a warning
(14 vs 16 must still agree; earlier days and diffs above 50 MXN or 0.01% still fail).
--allow-recharge-mismatch (or env ALLOW_RECHARGE_MISMATCH=1) is off by default; when set, a 01 vs 02
充值/提现/充值人数 mismatch on the latest day only is downgraded to WARN RECHARGE_MISMATCH_D with the exact gaps
(any earlier day still fails; the page keeps using 01).
"""
import sys, os, re, json, glob, datetime
from pathlib import Path
import numpy as np
import pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent))
import add_day
import classify_bonus

TOTAL_LABELS = {'总计', '合计', '小计'}
CAT_ORDER = ['首充/新人','亏损返现','投注返水/返利','VIP权益','签到','转盘/扭蛋','道具奖励','代理佣金','锦标赛/Jackpot','KYC/APP下载','人工/其他']
RET_KEYS = ['register','firstdeposit','depositors','tier1_firstdeposit','non_tier1_firstdeposit','login','bet']
RS_LABEL = [('register','注册会员'),('firstdeposit','首充会员'),('tier1_firstdeposit','一级首充会员'),('non_tier1_firstdeposit','非一级首充会员'),('depositors','充值会员'),('login','登录会员'),('bet','投注会员')]
errors, warns = [], []
NO_SNAP = False      # --no-snapshot: skip 09..13, keep the existing period snapshot untouched
ALLOW_RECHARGE_MISMATCH = False  # --allow-recharge-mismatch / ALLOW_RECHARGE_MISMATCH=1: latest-day 01 vs 02 充值/提现 mismatch -> warning only
ALLOW_BONUS_MISMATCH = False  # --allow-bonus-mismatch / ALLOW_BONUS_MISMATCH=1: latest-day tiny 01 vs 14/16 lag only
def err(m): errors.append(m)
def warn(m): warns.append(m)

def categorize(name):
    rules = [(r'首次充值|首充|连续充值','首充/新人'),(r'亏损返现','亏损返现'),(r'投注返佣|投注返利|返水','投注返水/返利'),
             (r'VIP升级|VIP活动|月奖金|月工资|周亏损','VIP权益'),(r'签到|新手任务','签到'),(r'转盘|扭蛋','转盘/扭蛋'),(r'道具|爆炸现金券','道具奖励'),
             (r'代理','代理佣金'),(r'竞标赛|锦标赛|Jackpot|厂商活动','锦标赛/Jackpot'),(r'APP下载|KYC','KYC/APP下载')]
    for pat, cat in rules:
        if re.search(pat, name, re.I): return cat
    return '人工/其他'
OVERRIDE = {'亏损返现': 'VIP权益'}      # 周一结算的“亏损返现”(ID 67) 按 VIP 周亏损返利归入 VIP权益
# 数据键仍用导出的「彩金类型.名称」（同一 ID 取最新日期上的账变名）。
# 展示名与排序由 activity_names.py 按配置后台活动名（经账变 ID 映射）写入 display/source/cfg_order：
# 配置后台活动在前，仅账变类型（如存送优惠、道具、后台赠送）在后。
KEEP_BONUS_CATS = {'赠送类', '佣金类'}

def latest_type_names(bx):
    """Latest verbatim 彩金类型.名称 per 彩金类型.ID from a 13/15/16 dataframe.
    Returns (id_to_name, aliases) where aliases lists IDs that had more than one name."""
    if bx is None or bx.empty or '彩金类型.ID' not in bx.columns or '彩金类型.名称' not in bx.columns:
        return {}, []
    w = bx.copy()
    if '日期' in w.columns:
        w = w[~w['日期'].astype(str).isin(TOTAL_LABELS)]
    w['彩金类型.ID'] = w['彩金类型.ID'].astype(str).str.strip()
    w['彩金类型.名称'] = w['彩金类型.名称'].astype(str).str.strip()
    w = w[~w['彩金类型.ID'].isin(TOTAL_LABELS | {'', 'nan', '-', 'None'})]
    w = w[~w['彩金类型.名称'].isin(TOTAL_LABELS | {'', 'nan', '-', 'None'})]
    aliases = []
    for i, ns in w.groupby('彩金类型.ID')['彩金类型.名称'].agg(lambda s: sorted(set(s))).items():
        if len(ns) > 1:
            aliases.append((str(i), ns))
    if '日期' in w.columns:
        w = w.sort_values('日期')
    latest = w.groupby('彩金类型.ID')['彩金类型.名称'].last().to_dict()
    return {str(i): n for i, n in latest.items()}, aliases

def apply_backend_type_names(d, id_to_name):
    """Attach 彩金类型.ID to bonus_types and rename catalog / daily keys / snapshot.uniq
    to the latest backend name. Returns list of (id, old, new)."""
    if not id_to_name:
        return []
    changes = []
    name_to_id = {n: i for i, n in id_to_name.items()}
    for t in d.get('bonus_types') or []:
        if t.get('id') in (None, ''):
            if t['name'] in name_to_id:
                t['id'] = str(name_to_id[t['name']])
            else:
                warn(f'彩金类型「{t["name"]}」在后台导出中找不到对应 彩金类型.ID，名称保持不变')
                continue
        else:
            t['id'] = str(t['id']).strip()
        i = t['id']
        if i not in id_to_name or t['name'] == id_to_name[i]:
            continue
        old, new = t['name'], id_to_name[i]
        changes.append((i, old, new))
        t['name'] = new
        for row in d.get('days') or []:
            bt = row.get('bonus_by_type') or {}
            if old not in bt:
                continue
            if new in bt and new != old:
                warn(f'{row.get("date")}: 彩金类型.ID {i} 更名 {old} → {new}，但当日已有「{new}」键，未自动合并')
            else:
                bt[new] = bt.pop(old)
        uniq = (d.get('snapshot') or {}).get('uniq') or {}
        if old in uniq and new not in uniq:
            uniq[new] = uniq.pop(old)
        elif old in uniq and new in uniq and new != old:
            uniq.pop(old, None)
    return changes

def num(s):
    if s is None: return np.nan
    s = str(s).strip().replace(',', '')
    if s in ('', '-', '--'): return np.nan
    pct = s.endswith('%'); s = s.rstrip('%')
    try: v = float(s)
    except ValueError: return np.nan
    return v / 100 if pct else v

class Raw:
    def __init__(self, d): self.d = d
    def files(self, pattern): return sorted(glob.glob(os.path.join(self.d, pattern)))
    def read(self, pattern, **kw):
        f = self.files(pattern)
        if len(f) != 1:
            err(f'需要且只能有 1 个 {pattern}，实际 {len(f)} 个'); return None
        for enc in ('utf-8-sig', 'gbk', 'gb18030'):
            try: return pd.read_csv(f[0], encoding=enc, dtype=str, keep_default_na=False, **kw)
            except UnicodeDecodeError: continue
        err(f'{pattern}: 无法解码'); return None

def split_total(df, col='日期'):
    return df[~df[col].isin(TOTAL_LABELS)].copy(), df[df[col].isin(TOTAL_LABELS)]
def numify(df, skip=()):
    for c in df.columns:
        if c not in skip: df[c] = df[c].map(num)
    return df
def need_cols(name, df, cols):
    miss = [c for c in cols if c not in df.columns]
    if miss: err(f'{name}: 缺少列 {miss}')
    return not miss
def check_sum(name, d, t, cols, tol=1.0, fatal=True):
    if t.empty: warn(f'[{name}] 无总计行'); return
    for c in cols:
        if c not in d.columns: continue
        s = d[c].sum(); tv = num(t.iloc[0][c])
        if pd.isna(tv): continue
        if abs(s - tv) > max(tol, abs(tv) * 1e-6):
            (err if fatal else warn)(f'[{name}] {c}: 日加总={s:,.3f} 总计行={tv:,.3f}')
def same_dates(name, dates, window):
    miss = sorted(set(window) - set(dates)); extra = sorted(set(dates) - set(window))
    if miss: err(f'{name}: 缺少日期 {miss[:5]}{"…" if len(miss) > 5 else ""}（共 {len(miss)} 天）')
    if extra: err(f'{name}: 多出窗口外日期 {extra[:5]}')

def arr(series, nd=2):
    return [None if pd.isna(x) else (round(float(x), nd) if nd else int(round(float(x)))) for x in series]
def compact(o):
    if isinstance(o, float): return int(round(o)) if abs(o) >= 1000 else round(o, 2)
    if isinstance(o, list): return [compact(x) for x in o]
    if isinstance(o, dict): return {k: compact(v) for k, v in o.items()}
    return o

def load_all(raw_dir):
    R = Raw(raw_dir); X = {}
    # 01
    p = R.read('01_*.csv')
    if p is None: return None
    if not need_cols('01', p, ['日期','注册人数','活跃人数','充值人数','首充人数','充值金额','提现金额','提现人数','投注金额','投注人数','公司输赢','总赠送金额','首充金额','首充赠送金额（不含彩金兑入）','老用户充值人数','老用户活跃人数','首充盈亏率','老用户盈亏率']): return None
    p, pt = split_total(p); p = numify(p, skip=('日期',)).sort_values('日期').reset_index(drop=True)
    DATES = list(p['日期'])
    if len(set(DATES)) != len(DATES): err('01: 日期重复')
    for d in DATES:
        try: datetime.date.fromisoformat(d)
        except ValueError: err(f'01: 日期格式异常 {d!r}')
    if errors: return None
    X['p'] = p; X['DATES'] = DATES; LAST = DATES[-1]
    check_sum('01平台报表', p, pt, ['注册人数','活跃人数','充值人数','首充人数','充值金额','提现金额','投注金额','公司输赢','总赠送金额','首充金额','老用户充值人数','提现人数','投注人数'])
    # 02
    r = R.read('02_*.csv')
    if r is not None and need_cols('02', r, ['日期','充值成功金额','提现成功金额','充值成功人数','充值成功率']):
        r, rt = split_total(r); r = numify(r, skip=('日期',)).sort_values('日期'); same_dates('02充值报表', list(r['日期']), DATES)
        m = p.merge(r, on='日期', suffixes=('', '_r'))
        gap = {}
        for a, b in [('充值金额','充值成功金额'),('提现金额','提现成功金额'),('充值人数','充值成功人数')]:
            dd = (m[a] - m[b]).abs(); bad = list(m.loc[dd > 1, '日期'])
            # Opt-in only (--allow-recharge-mismatch / ALLOW_RECHARGE_MISMATCH=1): a mismatch on the latest day only is a warning; older days still fail.
            if ALLOW_RECHARGE_MISMATCH and bad == [LAST]:
                gap[a] = float((m[a] - m[b])[m['日期'] == LAST].iloc[0])
            elif bad: err(f'[01 vs 02] {a} vs {b} 不一致日期: {bad}')
        if gap:
            gap = {a: float((m[a] - m[b])[m['日期'] == LAST].iloc[0]) for a, b in [('充值金额','充值成功金额'),('提现金额','提现成功金额'),('充值人数','充值成功人数')]}
            warn(f"RECHARGE_MISMATCH_D {LAST} 充值差 {gap.get('充值金额', 0):,.3f} 提现差 {gap.get('提现金额', 0):,.3f} 充值人数差 {gap.get('充值人数', 0):,.0f}（01 平台报表 − 02 充值报表；页面仍用 01，待复核）")
        X['r'] = r
    # 03
    fd = R.read('03_*.csv')
    if fd is not None and need_cols('03', fd, ['日期','首充投充比','首充2日复充人数'] + [f'首充复充率{k}日' for k in range(1, 8)]):
        fd, fdt = split_total(fd); fd = numify(fd, skip=('日期',)).sort_values('日期').reset_index(drop=True); same_dates('03首充日报', list(fd['日期']), DATES); X['fd'] = fd
    # 04
    v = R.read('04_*.csv')
    if v is not None and need_cols('04', v, ['日期','VIP等级','活跃人数','投注金额','充值金额']):
        v, vt = split_total(v)
        # VIP等级 非整数（如后台偶发的「-」未定级行）不计入分级数据，只提示，不改原始文件
        lv = v['VIP等级'].astype(str).str.strip(); okl = lv.str.fullmatch(r'\d+')
        if (~okl).any():
            bv = v[~okl]; bd = sorted(bv['日期'].astype(str).unique())
            warn(f"04 VIP报表有 {int((~okl).sum())} 行 VIP等级 非整数（{', '.join(sorted(set(lv[~okl])))}），已跳过不计入分级：日期 {', '.join(bd)}；投注金额 {np.nansum([num(x) for x in bv['投注金额']]):,.2f}，充值金额 {np.nansum([num(x) for x in bv['充值金额']]):,.2f}")
            v = v[okl].copy()
        v = numify(v, skip=('日期',)); v['VIP等级'] = v['VIP等级'].astype(int); same_dates('04VIP报表', list(v['日期'].unique()), DATES)
        vs = v.groupby('日期')[['充值金额','投注金额']].sum().reindex(DATES)
        for c in ['充值金额','投注金额']:
            dd = vs[c].values - p[c].values; bad = [(DATES[i], round(float(dd[i]), 3)) for i in range(len(DATES)) if abs(dd[i]) > 1]
            if bad: warn(f'[04 vs 01] VIP{c}与平台报表不一致 {len(bad)} 天（已知的口径差异，以平台报表为准）')
        X['v'] = v
    # 05
    mo = R.read('05_*.csv')
    if mo is not None and need_cols('05', mo, ['日期','首充成本','首充LTV7日','首充LTV14日','首充LTV30日']):
        mo, mot = split_total(mo); mo = numify(mo, skip=('日期',)).sort_values('日期').reset_index(drop=True); same_dates('05大盘日报', list(mo['日期']), DATES); X['mo'] = mo
    # 06-12 retention (two header rows)
    ret = {}
    for key in (RET_KEYS[:3] if NO_SNAP else RET_KEYS):
        f = R.files(f'*_retention_dapan_{key}.csv')
        if len(f) != 1: err(f'需要且只能有 1 个 *_retention_dapan_{key}.csv，实际 {len(f)} 个'); continue
        raw = pd.read_csv(f[0], encoding='utf-8-sig', dtype=str, header=None, keep_default_na=False)
        h1, h2 = list(raw.iloc[0]), list(raw.iloc[1]); cols = []; cur = ''
        for a, b in zip(h1, h2):
            cur = a if a else cur; cols.append(a if not b else f'{cur}_{b}')
        body = raw.iloc[2:].copy(); body.columns = cols
        if not need_cols(f'留存{key}', body, ['日期','人数','2日_登录','2日_充值','3日_登录','3日_充值','7日_登录','7日_充值','30日_登录','30日_充值']): continue
        body = body[~body['日期'].isin(TOTAL_LABELS)].sort_values('日期'); same_dates(f'留存{key}', list(body['日期']), DATES)
        rows = []
        for _, row in body.iterrows():
            d = row['日期']; rec = {'日期': d, '人数': int(num(row['人数']))}
            for c in cols[2:]:
                per = int(c.split('日')[0]); cnt = int(row[c].split('/')[0])
                rec[c] = cnt if (pd.Timestamp(d) + pd.Timedelta(days=per - 1)) <= pd.Timestamp(LAST) else None   # N日留存在 d+(N-1) 日结束后才成熟
            rows.append(rec)
        ret[key] = pd.DataFrame(rows).set_index('日期')
    X['ret'] = ret
    # 13
    bt = None if NO_SNAP else R.read('13_*.csv')
    if bt is not None and need_cols('13', bt, ['彩金类型.ID','彩金类型.名称','总赠送金额','总赠送人数(赠送+佣金)']):
        bt_tot = bt[bt['彩金类型.ID'].isin(TOTAL_LABELS)]; bt = bt[~bt['彩金类型.ID'].isin(TOTAL_LABELS)]
        bt = numify(bt, skip=('彩金类型.ID','彩金类型.名称','账变类型-彩金')); X['bt'] = bt; X['bt_tot'] = bt_tot
    # 14
    fl14 = R.files('14_*.csv')
    if not fl14:
        err('缺少 14_*.csv（彩金日报）'); bd = None
    else:
        parts14, tot14 = [], []
        for fp in fl14:
            for enc in ('utf-8-sig', 'gbk', 'gb18030'):
                try:
                    x = pd.read_csv(fp, encoding=enc, dtype=str, keep_default_na=False)
                    break
                except UnicodeDecodeError:
                    x = None
            if x is None:
                err(f'{fp}: 无法解码'); continue
            if not need_cols(Path(fp).name, x, ['日期','总赠送金额','佣金赠送金额','彩金赠送金额','彩金兑入金额']):
                continue
            x, xt = split_total(x)
            parts14.append(x)
            if not xt.empty: tot14.append(xt)
        if parts14:
            bd = pd.concat(parts14, ignore_index=True)
            if bd['日期'].duplicated().any():
                dups = sorted(bd.loc[bd['日期'].duplicated(), '日期'].unique())
                err(f'14 各分段日期重叠: {dups[:5]}（共 {len(dups)} 天）')
            bd = numify(bd, skip=('日期',)).sort_values('日期').reset_index(drop=True)
            same_dates('14彩金日报', list(bd['日期']), DATES)
            bdt = pd.concat(tot14, ignore_index=True) if tot14 else pd.DataFrame()
            check_sum('14彩金日报', bd, bdt, ['总赠送金额','佣金赠送金额','充值金额'])
            X['bd'] = bd
    # 15/16
    parts = []; fl = R.files('1[56]_bonus_detail*.csv')
    if not fl: err('缺少 15_/16_bonus_detail*.csv（彩金明细）')
    for f in fl:
        x = pd.read_csv(f, encoding='utf-8-sig', dtype=str, keep_default_na=False)
        if not need_cols(os.path.basename(f), x, ['日期','彩金类型.ID','彩金类型.名称','总赠送金额','总赠送人数(赠送+佣金)']): continue
        x, xt = split_total(x); x = x[~x['彩金类型.名称'].str.contains('小计|合计|总计')]
        x = numify(x, skip=('日期','彩金类型.ID','彩金类型.名称','账变类型-彩金')); parts.append(x)
    if parts:
        bx = pd.concat(parts).sort_values(['日期','彩金类型.ID']).drop_duplicates(['日期','彩金类型.ID'])
        same_dates('彩金明细(15/16 合并)', list(bx['日期'].unique()), DATES); X['bx'] = bx
    # 17
    g = R.read('17_*.csv')
    if g is not None and need_cols('17', g, ['日期','游戏分类.名称','投注金额','公司输赢']):
        g, gt = split_total(g); g = numify(g, skip=('日期','游戏分类.ID','游戏分类.名称')); same_dates('17游戏分类', list(g['日期'].unique()), DATES)
        gs = g.groupby('日期')[['投注金额','公司输赢']].sum().reindex(DATES)
        for c in ['投注金额','公司输赢']:
            dd = gs[c].values - p[c].values; bad = [d for d, x in zip(DATES, dd) if abs(x) > 1]
            if bad: warn(f'[17 vs 01] 游戏分类{c}与平台报表不一致 {len(bad)} 天（已知的口径差异，以平台报表为准）')
        X['g'] = g
    return X

def load_vendor(raw_dir, DATES, X):
    """19_game_vendor_daily_MXN*.csv (optional): per date x vendor x game. Aggregated to per date x vendor {bet, ggr}.
    Checks: required columns, 总计 row = sum of rows, exactly the window dates, and per-date 投注金额/公司输赢 = file 17 (±2 MXN).
    Any problem -> warning, returns None (厂商分类 not updated for this window; nothing else is affected).
    投注人数 is per game and is NOT aggregated (it can't be summed to vendor level)."""
    skip = '厂商分类本次不更新'
    fs = sorted(glob.glob(os.path.join(raw_dir, '19_*.csv')))
    if not fs: warn(f'{skip}（缺 19_game_vendor_daily_MXN.csv，其余数据照常更新）'); return None
    if len(fs) > 1: warn(f'{skip}（19_*.csv 有 {len(fs)} 个，只能有 1 个）'); return None
    try: v = pd.read_csv(fs[0], encoding='utf-8-sig', dtype=str, keep_default_na=False)
    except Exception as ex: warn(f'{skip}（19 无法读取：{ex}）'); return None
    miss = [c for c in ['日期','游戏厂商标签.名称','投注金额','公司输赢'] if c not in v.columns]
    if miss: warn(f'{skip}（19 缺少列 {miss}）'); return None
    v, vt = split_total(v)
    v = v[~v['游戏厂商标签.名称'].astype(str).str.contains('小计|合计|总计')].copy()
    for c in ['投注金额','公司输赢']: v[c] = v[c].map(num)
    bad = []
    if not vt.empty:
        for c in ['投注金额','公司输赢']:
            tv = num(vt.iloc[0][c]); sv = v[c].sum()
            if not pd.isna(tv) and abs(sv - tv) > max(2, abs(tv) * 1e-6): bad.append(f'{c} 明细合计 {sv:,.2f} ≠ 总计行 {tv:,.2f}')
    ds = set(v['日期'])
    if ds != set(DATES): bad.append(f'日期与窗口不一致（缺 {len(set(DATES) - ds)} 天，多 {len(ds - set(DATES))} 天）')
    g = X.get('g')
    if g is None: bad.append('没有 17 游戏分类可对账')
    else:
        a = v.groupby('日期')[['投注金额','公司输赢']].sum(); b = g.groupby('日期')[['投注金额','公司输赢']].sum()
        for c in ['投注金额','公司输赢']:
            dd = (a[c].reindex(DATES) - b[c].reindex(DATES)).abs()
            off = [d for d, x in dd.items() if not (x <= 2)]
            if off: bad.append(f'{c} 与 17 游戏分类不一致 {len(off)} 天（如 {off[0]}）')
    if bad: warn(f'{skip}（19 校验未通过：{"；".join(bad)}）'); return None
    agg = v.groupby(['日期','游戏厂商标签.名称'])[['投注金额','公司输赢']].sum()
    out = {}
    for (d, n), r in agg.iterrows():
        if r['投注金额'] == 0 and r['公司输赢'] == 0: continue
        out.setdefault(d, {})[str(n).strip()] = {'bet': compact(float(r['投注金额'])), 'ggr': compact(float(r['公司输赢']))}
    print(f'19 厂商：{len(DATES)} 天，{agg.index.get_level_values(1).nunique()} 个厂商，逐日投注金额/公司输赢与 17 一致（±2 MXN）')
    return out

def load_recipients(raw_dir, DATES):
    """18_bonus_recipients.json (optional): cross-activity de-duplicated 赠送人数 per window (config backend 奖励发放记录).
    Missing or invalid -> warn and return None; the update goes on and 赠送人数/人均赠送 show 「—」 for that day.
    Needs the latest day and the latest-30-day window; optional: latest 7 days, latest 14 days, previous 14 days, previous day, previous 30 days (missing -> warn, shows 「—」)."""
    skip = '赠送人数未更新：配置后台未登录或查询失败'
    fp = Path(raw_dir) / '18_bonus_recipients.json'
    if not fp.exists():
        warn(f'{skip}（缺 18_bonus_recipients.json，其余数据照常更新）'); return None
    try:
        wins = json.loads(fp.read_text('utf-8'))['windows']
    except Exception as ex:
        warn(f'{skip}（18_bonus_recipients.json 无法解析：{ex}）'); return None
    last = DATES[-1]; d30 = (datetime.date.fromisoformat(last) - datetime.timedelta(days=29)).isoformat()
    out, bad = {}, []
    for w in wins:
        f, t, u = w.get('from'), w.get('to'), w.get('users')
        if not (f and t and f <= t <= last) or not isinstance(u, int) or u <= 0:
            bad.append(f'窗口不合法 {w}'); continue
        if w.get('grants') is not None and u > w['grants']: bad.append(f'赠送人数 {u} 大于发放笔数 {w["grants"]}（{f}..{t}）'); continue
        out[f'{f}..{t}'] = u
    for need in (f'{last}..{last}', f'{d30}..{last}'):
        if need not in out: bad.append(f'缺少窗口 {need}（最新一天和最近 30 天必须有）')
    if bad:
        warn(f'{skip}（18_bonus_recipients.json 校验未通过：{"；".join(bad)}）'); return None
    L = datetime.date.fromisoformat(last); day = lambda k: (L - datetime.timedelta(days=k)).isoformat()
    for k, lab in ((f'{day(6)}..{last}', '最近 7 天'), (f'{day(13)}..{day(7)}', '再前 7 天'), (f'{day(13)}..{last}', '最近 14 天'), (f'{day(27)}..{day(14)}', '再前 14 天'), (f'{day(1)}..{day(1)}', '前一天'), (f'{day(59)}..{day(30)}', '再前 30 天')):
        if k not in out: warn(f'赠送人数未更新（{lab} {k}）：配置后台未登录或查询失败，该区间显示「—」')
    return out

def build_snapshot(X, bx, DATES, RETD, types, snap_from, snap_to):
    SD = [d for d in DATES if snap_from <= d <= snap_to]
    uq = X['bt'].set_index('彩金类型.名称')['总赠送人数(赠送+佣金)']
    tot = X['bt_tot']; uniq_total = int(num(tot.iloc[0]['总赠送人数(赠送+佣金)'])) if not tot.empty else None
    sdet = bx[bx['日期'].isin(SD)].groupby('彩金类型.名称')['总赠送金额'].sum()
    for _, row in X['bt'].iterrows():                      # 13 必须与快照区间的明细一致，否则说明导出的日期范围不对
        nm = row['彩金类型.名称']; a = sdet.get(nm, 0.0)
        if abs(a - row['总赠送金额']) > 1: err(f'[13 vs 明细] {nm} 金额 {row["总赠送金额"]:,.3f} vs 快照区间明细 {a:,.3f}（13 的日期范围与快照区间不一致？）')
    RS = []
    for key, label in RS_LABEL:
        row = [label]
        for per in ['2','3','7','30']:
            for t in ['l','d']:
                vv = [x for d, x in zip(DATES, RETD[key][t + per]) if d in SD]; nn = [n for d, n in zip(DATES, RETD[key]['n']) if d in SD]
                den = sum(n for x, n in zip(vv, nn) if x is not None); nu = sum(x for x in vv if x is not None)
                row.append(round(nu / den * 100, 2) if den else None)
        RS.append(row)
    return compact({'from': snap_from, 'to': snap_to, 'uniq_total': uniq_total, 'uniq_by': {t: int(uq.get(t, 0)) for t in types}, 'cohort_rows': RS})

def build(X, dmap, snap_from, snap_to):
    """Returns (rows, game_cats_order_candidates, types_order, type_cat_new, snapshot) following build_dashboard.py exactly."""
    p, DATES = X['p'], X['DATES']; LAST = DATES[-1]
    mature = lambda d, n: (pd.Timestamp(d) + pd.Timedelta(days=n - 1)) <= pd.Timestamp(LAST)
    fd, mo, bd, bx, v, g, r = X['fd'], X['mo'], X['bd'], X['bx'], X['v'], X['g'], X['r']
    # reconciliation: 彩金 detail vs 彩金日报 vs 平台
    s_det = bx.groupby('日期')['总赠送金额'].sum().reindex(DATES)
    for i, d in enumerate(DATES):
        a, b, c = s_det[d], bd.set_index('日期').loc[d, '总赠送金额'], p.loc[i, '总赠送金额']
        if abs(a - b) > 1 or abs(b - c) > 1:
            # Opt-in only: tiny 01 vs 14/16 lag on the latest day (backend sync). All other mismatches still fail.
            lag = max(abs(b - c), abs(a - c))
            cap = max(50.0, abs(float(b)) * 1e-4)  # 50 MXN or 0.01%
            if ALLOW_BONUS_MISMATCH and d == DATES[-1] and abs(a - b) <= 1 and lag <= cap:
                warn(f'[彩金对账] {d}: 明细={a:,.3f} 彩金日报={b:,.3f} 平台={c:,.3f}（已用 --allow-bonus-mismatch 忽略平台报表同步延迟）')
            else:
                err(f'[彩金对账] {d}: 明细={a:,.3f} 彩金日报={b:,.3f} 平台={c:,.3f}')
    fdi = fd.set_index('日期').reindex(DATES); moi = mo.set_index('日期').reindex(DATES); bdi = bd.set_index('日期').reindex(DATES); ri = r.set_index('日期').reindex(DATES)
    fdmat = lambda k: [None if not mature(d, k) else (None if pd.isna(x) else round(float(x) * 100, 2)) for d, x in zip(DATES, fdi[f'首充复充率{k}日'])]
    P = {'reg': arr(p['注册人数'],0), 'act': arr(p['活跃人数'],0), 'dep': arr(p['充值人数'],0), 'fd': arr(p['首充人数'],0), 'depAmt': arr(p['充值金额']),
         'wd': arr(p['提现金额']), 'wdN': arr(p['提现人数'],0), 'bet': arr(p['投注金额']), 'betN': arr(p['投注人数'],0), 'ggr': arr(p['公司输赢']),
         'bonus': arr(p['总赠送金额']), 'fdAmt': arr(p['首充金额']), 'oldN': arr(p['老用户充值人数'],0), 'fdBonus': arr(p['首充赠送金额（不含彩金兑入）']),
         'fdGGRr': arr(p['首充盈亏率'] * 100), 'oldGGRr': arr(p['老用户盈亏率'] * 100), 'okRate': arr(ri['充值成功率'] * 100), 'fdCost': arr(moi['首充成本']),
         'ltv7': [x if mature(d, 7) else None for d, x in zip(DATES, arr(moi['首充LTV7日']))],
         'ltv14': [x if mature(d, 14) else None for d, x in zip(DATES, arr(moi['首充LTV14日']))],
         'ltv30': [x if mature(d, 30) else None for d, x in zip(DATES, arr(moi['首充LTV30日']))],
         'fdRe': [fdmat(k) for k in range(1, 8)], 'oldAct': arr(p['老用户活跃人数'],0), 'fdBet': arr(p['首充金额'].values * fdi['首充投充比'].values, 0),
         'comm': arr(bdi['佣金赠送金额'])}  # 报表中的「彩金赠送金额」「彩金兑入金额」不写入：无彩金钱包，奖励直接进本金钱包
    # 新充用户（后台口径：当日注册且当日首充；首充的子集）。列缺失只告警，页面显示「—」
    for k, col, src, nd in (('ndN', '新充人数', p, 0), ('ndAmt', '新充金额', p, 2), ('nd1Amt', '一级新充金额', p, 2), ('nd1N', '一级新充人数', moi, 0)):
        if col in src.columns: P[k] = arr(src[col], nd)
        else: P[k] = [None] * len(DATES); warn(f'新充用户：报表缺少「{col}」列，这几天显示「—」')
    if '新充付费率' in p.columns:
        for i, d in enumerate(DATES):
            b, n, r_ = p.loc[i, '新充付费率'], P['ndN'][i], P['reg'][i]
            if n is not None and r_ and not pd.isna(b) and abs(n / r_ * 100 - float(b) * 100) > 0.02: warn(f'[新充付费率] {d}: 后台 {float(b)*100:.2f}% vs 新充人数÷注册人数 {n / r_ * 100:.2f}%')
    fd2 = [None if not mature(d, 2) else x for d, x in zip(DATES, arr(fdi['首充2日复充人数'], 0))]
    # retention
    RETD = {}
    for key, sub in X['ret'].items():
        sub = sub.reindex(DATES); RETD[key] = {'n': arr(sub['人数'], 0)}
        for per in ['2','3','7','30']:
            for t, tk in [('登录','l'),('充值','d')]:
                RETD[key][f'{tk}{per}'] = [None if pd.isna(x) else int(x) for x in sub[f'{per}日_{t}']]
    if RETD['firstdeposit']['n'] != P['fd']: warn('留存(首充会员)队列人数与 01 首充人数不一致（页面以 01 为准）')
    if RETD['depositors']['n'] != P['dep']: warn('留存(充值会员)队列人数与 01 充值人数不一致（页面以 01 为准）')
    if fd2 != RETD['firstdeposit']['d2']: warn('03 首充2日复充人数 与 留存(首充会员)次日充值人数不一致（页面使用留存报表值）')
    # game / vip
    cats_g = list(g.groupby('游戏分类.名称')['投注金额'].sum().sort_values(ascending=False).index)
    G = {}
    for c in cats_g:
        s = g[g['游戏分类.名称'] == c].set_index('日期').reindex(DATES); G[c] = (arr(s['投注金额']), arr(s['公司输赢']))
    levels = sorted(v['VIP等级'].unique()); V = {}
    for L in levels:
        s = v[v['VIP等级'] == L].set_index('日期').reindex(DATES)
        V[int(L)] = (arr(s['活跃人数'].fillna(0), 0), arr(s['投注金额'].fillna(0)), arr(s['充值金额'].fillna(0)))
    # bonus types — storage keys are 彩金类型.名称; display names applied later via activity_names
    latest, aliases = latest_type_names(bx)
    for i, ns in aliases:
        warn(f'彩金类型.ID {i} 在本窗口出现多个名称 {ns}，已采用最新后台名称「{latest[i]}」')
    bx2 = bx.copy()
    bx2['_id'] = bx2['彩金类型.ID'].astype(str).str.strip()
    bx2['_name'] = bx2['_id'].map(latest).fillna(bx2['彩金类型.名称'].astype(str).str.strip())
    if '账变类型-彩金' in bx2.columns:
        bx2 = bx2[bx2['账变类型-彩金'].isin(KEEP_BONUS_CATS)]
    active = bx2.groupby('_name')['总赠送金额'].sum()
    types = list(active[active.abs() > 0].sort_values(key=lambda s: s.abs(), ascending=False).index)
    BAMT, BN = {}, {}
    for t in types:
        s = bx2[bx2['_name'] == t].set_index('日期').reindex(DATES)
        BAMT[t] = arr(s['总赠送金额'].fillna(0)); BN[t] = arr(s['总赠送人数(赠送+佣金)'].fillna(0), 0)
    # snapshot (period-level): 去重人数 from 13, cohort table from 06-12 over [snap_from, snap_to]
    snapshot = None
    if not NO_SNAP:
        snapshot = build_snapshot(X, bx, DATES, RETD, types, snap_from, snap_to)
    # rows
    rows = []
    for i, d in enumerate(DATES):
        row = {'date': d}
        for k in ['reg','act','dep','fd','depAmt','wd','wdN','bet','betN','ggr','bonus','fdAmt','oldN','oldAct','fdBonus','fdBet','comm','fdGGRr','oldGGRr','okRate','fdCost','ltv7','ltv14','ltv30','ndN','ndAmt','nd1Amt','nd1N']:
            row[k] = P[k][i]
        row['fdRe'] = [fdre[i] for fdre in P['fdRe']]
        row['ret'] = {}
        for key in ['register','firstdeposit','depositors']:
            o = {}
            for k in ['n','l2','d2','l3','d3','l7','d7','l30','d30']:
                if k == 'n' and key != 'register': continue
                o[k] = RETD[key][k][i]
            row['ret'][key] = o
        row['game'] = {c: {'bet': G[c][0][i], 'ggr': G[c][1][i]} for c in cats_g}
        row['vip'] = {str(L): {'act': V[L][0][i], 'bet': V[L][1][i], 'dep': V[L][2][i]} for L in V}
        row['bonus_by_type'] = {t: {'amt': BAMT[t][i], 'n': BN[t][i]} for t in types}
        rows.append(compact(row))
    return rows, cats_g, types, snapshot

def main():
    a = sys.argv[1:]
    if not a or a[0].startswith('-'): sys.exit(__doc__)
    global NO_SNAP, ALLOW_BONUS_MISMATCH, ALLOW_RECHARGE_MISMATCH
    raw_dir = a[0]; dry = '--dry-run' in a; NO_SNAP = '--no-snapshot' in a
    ALLOW_RECHARGE_MISMATCH = '--allow-recharge-mismatch' in a or os.environ.get('ALLOW_RECHARGE_MISMATCH', '').lower() in ('1', 'true', 'yes')
    ALLOW_BONUS_MISMATCH = '--allow-bonus-mismatch' in a or os.environ.get('ALLOW_BONUS_MISMATCH', '').lower() in ('1', 'true', 'yes')
    if '--data' in a: add_day.DATA = Path(a[a.index('--data') + 1])
    if not os.path.isdir(raw_dir): sys.exit(f'ERROR: {raw_dir} 不是目录')
    X = load_all(raw_dir)
    if X is None or errors:
        for e in errors: print('ERROR', e)
        sys.exit('raw_to_days: 输入不完整/不合法，未写入任何数据')
    DATES = X['DATES']
    RECIP = load_recipients(raw_dir, DATES) if '--no-recipients' not in a else None
    VEND = load_vendor(raw_dir, DATES, X)
    man = {}
    mf = Path(raw_dir) / 'manifest.json'
    if mf.exists(): man = json.loads(mf.read_text('utf-8'))
    if man.get('currency', 'MXN') != 'MXN': err(f"manifest.currency={man.get('currency')} 不是 MXN")
    if man.get('window_from') and (man['window_from'] != DATES[0] or man['window_to'] != DATES[-1]):
        err(f"manifest 窗口 {man['window_from']}..{man['window_to']} 与 01 报表日期 {DATES[0]}..{DATES[-1]} 不一致")
    exp = datetime.date.fromisoformat(DATES[0]); 
    for d in DATES[1:]:
        exp += datetime.timedelta(days=1)
        if d != exp.isoformat(): err(f'01 日期不连续：缺 {exp.isoformat()}'); break
    mex_today = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=6)).date()
    if '--allow-today' not in a and datetime.date.fromisoformat(DATES[-1]) >= mex_today:
        err(f'窗口最后一天 {DATES[-1]} 在墨西哥时间尚未结束（今天={mex_today}）；只能导出到昨天')
    snap_to = man.get('snapshot_to') or DATES[-1]; snap_from = man.get('snapshot_from') or DATES[max(0, len(DATES) - 30)]
    if not NO_SNAP and (snap_from < DATES[0] or snap_to > DATES[-1] or snap_from > snap_to): err(f'快照区间 {snap_from}..{snap_to} 不在窗口内')
    if errors:
        for e in errors: print('ERROR', e)
        sys.exit('raw_to_days: 未写入任何数据')
    rows, cats_g, types, snap = build(X, None, snap_from, snap_to)
    if errors:
        for e in errors: print('ERROR', e)
        sys.exit('raw_to_days: 对账失败，未写入任何数据')
    # ---- upsert
    if add_day.DATA.exists(): d = add_day.load()
    else:
        d = {'meta': {'title': 'Betroia运营看板', 'currency': 'MXN', 'timezone': '墨西哥时间', 'fx_usd_mxn': 17.42, 'fx_usd_mxn_schedule': [{'from': '2026-01-01', 'rate': 17.42}, {'from': '2027-01-01', 'rate': 20.4}], 'opened_on': '2026-06-26', 'launched_on': '2026-08-14'}, 'game_cats': [], 'bonus_types': [],
             'bonus_cat_order': list(CAT_ORDER), 'snapshot': {}, 'days': []}
    d.setdefault('meta', {}).setdefault('fx_usd_mxn_schedule', [{'from': '2026-01-01', 'rate': 17.42}, {'from': '2027-01-01', 'rate': 20.4}])   # 汇率节点（Evan 2026-12-31）：2027-01-01 起 20.4，之前 17.42
    if d['days'] and not ('--allow-gap' in a):
        last = datetime.date.fromisoformat(d['days'][-1]['date'])
        if datetime.date.fromisoformat(DATES[0]) > last + datetime.timedelta(days=1):
            sys.exit(f"ERROR 窗口起点 {DATES[0]} 与已有数据终点 {last} 之间有缺口；请导出更长的窗口（或 --allow-gap）。未写入任何数据")
    known_g = list(d['game_cats'])
    for c in cats_g:
        if c not in known_g:
            known_g.append(c)
            if d['days']: warn(f'新增游戏分类: {c}（旧日期补 0）')
    d['game_cats'] = known_g
    id_to_name, aliases = latest_type_names(X['bx'])
    for i, ns in aliases:
        warn(f'彩金类型.ID {i} 出现多个名称 {ns}，已采用最新后台名称「{id_to_name[i]}」')
    for i, old, new in apply_backend_type_names(d, id_to_name):
        warn(f'彩金类型.ID {i} 后台名称已更新：{old} → {new}（已按最新后台名称改写目录和每日数据）')
    name_to_id = {n: i for i, n in id_to_name.items()}
    names = {t['name'] for t in d['bonus_types']}
    for t in types:
        if t not in names:
            cat = OVERRIDE.get(t, categorize(t))
            rec = {'name': t, 'cat': cat}
            if t in name_to_id:
                rec['id'] = str(name_to_id[t])
            d['bonus_types'].append(rec); names.add(t)
            if d['days']: warn(f'新增彩金类型: {t} → 分类「{cat}」{"（兜底分类，请人工确认）" if cat == "人工/其他" else ""}')
    for r in d['days']:                                    # 只给已有游戏数据的完整日补齐新分类；开盘历史日保持无 game/vip
        if r.get('game'):
            for c in known_g:
                r['game'].setdefault(c, {'bet': 0, 'ggr': 0})
    by_date = {r['date']: r for r in d['days']}
    for row in rows:
        row['game'] = {c: row['game'].get(c, {'bet': 0, 'ggr': 0}) for c in known_g}
        row['bonus_by_type'] = {t['name']: row['bonus_by_type'].get(t['name'], {'amt': 0, 'n': 0}) for t in d['bonus_types']}
        cur = by_date.get(row['date'])
        if cur is None:
            cur = {'date': row['date']}; d['days'].append(cur); by_date[row['date']] = cur
        add_day.merge(cur, row)
        if VEND is not None: cur['vendor'] = VEND.get(row['date'], {})   # 整天替换（不与旧值合并）
    if snap is not None:
        d['snapshot'] = {'from': snap['from'], 'to': snap['to'], 'uniq_total': snap['uniq_total'],
                         'uniq': {t['name']: snap['uniq_by'].get(t['name'], 0) for t in d['bonus_types']},
                         'cohort_rows': [{'name': r[0], 'vals': r[1:], 'computed': r[0] in ('注册会员','首充会员','充值会员')} for r in snap['cohort_rows']]}
    else:
        warn(f"--no-snapshot: 区间级数据（去重人数 / 分群留存对比）保持 {d['snapshot'].get('from')}..{d['snapshot'].get('to')} 不变")
    if RECIP:
        bu = d.setdefault('bonus_users', {}); bu.update(RECIP)
        cut = (datetime.date.fromisoformat(DATES[-1]) - datetime.timedelta(days=45)).isoformat()
        for k in [k for k in bu if k.split('..')[0] != k.split('..')[1] and k.split('..')[1] < cut]: bu.pop(k)   # 单日值全部保留；多日窗口只留最近 45 天内结束的
    try:
        results, sp = classify_bonus.apply(d)
        n_u = sum(1 for r in results if r['uncertain'])
        warns.append(f'活动生命周期已按活动站/发放记录分类（{sp or "无 data.js"}），{n_u} 个待确认')
    except Exception as ex:
        warn(f'活动生命周期分类失败，保留已有 life 字段：{ex}')
    e2, w2 = add_day.check(d); errors.extend(e2); warns.extend(w2)
    for w in warns: print('WARN', w)
    if errors:
        for e in errors: print('ERROR', e)
        sys.exit('raw_to_days: 校验失败，未写入任何数据')
    if dry: print(f'dry-run ok: 窗口 {DATES[0]}..{DATES[-1]}，{len(rows)} 天，数据文件共 {len(d["days"])} 天（未写入）'); return
    add_day.save(d)
    print(f'ok: 窗口 {DATES[0]}..{DATES[-1]} 已写入；数据文件共 {len(d["days"])} 天，数据更新至 {d["days"][-1]["date"]}')

if __name__ == '__main__':
    main()
