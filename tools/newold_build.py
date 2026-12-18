#!/usr/bin/env python3
"""活动看板「新老用户」数据（Evan 2026-12-14 定口径）。明文数据只放 private/，本脚本不含数据和后台地址。
口径：按数数用户表 local_register_time（UTC-6）判定，注册当天=第1天，第1–7天=新用户，第8天起=老用户（新人活动里超过7天的也算老用户）；
      没有注册时间的会员记「未知」。分母（近7天注册人数）用数数注册人数。运营看板的新老用户不受影响。
数据：现金类活动 = 数数 wallet_change 按账变类型ID直接按 新/老 汇总（金额 total_give，人数 = 金额≠0 的去重会员，与看板赠送人数一致）；
      道具类（54/83/39）= 看板现有逐笔归属（private/item_sources.py attribute()，配置后台道具记录），会员ID 对数数注册日；
      无道具拆分的日期，道具分类整体按数数该账变类型拆。
  python3 tools/newold_build.py ingest <pc_query 输出.json>   并入 private/newold/store.json（窗口内日期覆盖）
  python3 tools/newold_build.py build [--merge] [--quiet]   计算 + 逐日逐活动核对（新+老+未知 == 看板该活动金额/人数）；--merge 写入 private/data/data.json 的 newold
退出码：0 正常（核对差额只打印 NEWOLD_DIFF）；2 用法；3 数据缺失/结构错误；4 最新一天有无法解释的差额（数数金额与看板不同 / 人数差；--merge 时最新一天不写入）。
道具「差额（报表口径）」（没有逐笔会员）和道具拆分零头（<1）属于已知可解释差额，只打印 NEWOLD_DIFF，不拦。
"""
import json, sys, pathlib, collections, datetime
ROOT = pathlib.Path(__file__).resolve().parent.parent
PRIV = ROOT / 'private'
DATA = PRIV / 'data' / 'data.json'
STORE = PRIV / 'newold' / 'store.json'
OUTF = PRIV / 'newold' / 'newold.json'
ITEM_CATS = {'54': '存款优惠道具奖励', '83': '游戏免费道具', '39': '现金道具奖励'}
UNC, DIFF = '归属不确定', '差额（报表口径）'
TOL_AMT = 0.5
add = lambda d, k: (datetime.date.fromisoformat(d) + datetime.timedelta(days=k)).isoformat()

def ingest(path):
    j = json.loads(pathlib.Path(path).read_text('utf-8'))
    bad = [k for k, v in j['q'].items() if 'fail' in v or v.get('more')]
    if bad: print('NEWOLD_INGEST_FAIL 查询失败或结果被截断：', bad); return 3
    st = json.loads(STORE.read_text('utf-8')) if STORE.exists() else {'reg': {}, 'cash': {}, 'any': {}}
    F, T, RF = j['from'], j['to'], j.get('regfrom') or j['from']
    reg = {}
    for k, v in j['q'].items():
        if k.startswith('reg_'):
            for d, n, ids in v['rows']:
                L = [x for x in (ids or '').split(',') if x]
                if int(n) != len(L): print('NEWOLD_INGEST_FAIL 注册名单人数不符', d, n, len(L)); return 3
                reg[d] = L
    for d in list(st['reg']):
        if RF <= d <= T: del st['reg'][d]
    st['reg'].update(reg)
    cash = collections.defaultdict(list); anyu = collections.defaultdict(dict)
    for k, v in j['q'].items():
        if k.startswith('cash_'):
            for d, c, b, n, ua, up, amt in v['rows']: cash[d].append([str(c), b, int(up), round(float(amt or 0), 4)])
        elif k.startswith('any_'):
            for d, b, u in v['rows']: anyu[d][b] = int(u)
    d = F
    while d <= T:
        st['cash'][d] = cash.get(d, []); st['any'][d] = anyu.get(d, {}); d = add(d, 1)
    st['through'] = max(st.get('through') or T, T)
    STORE.write_text(json.dumps(st, separators=(',', ':')), 'utf-8')
    print('NEWOLD_INGEST_OK', F, T, '注册日', len(reg), '账变日', len(cash)); return 0

def units_of(d):
    """复刻 app.js ACTU：活动名 → 该活动包含的彩金类型（名称、ID）。"""
    m = collections.OrderedDict()
    for t in d['bonus_types']:
        m.setdefault(t.get('display') or t['name'], []).append((t['name'], str(t['id'])))
    return m

def build(merge=False, quiet=False):
    sys.path.insert(0, str(PRIV))
    import item_sources as IS
    d = json.loads(DATA.read_text('utf-8')); days = {x['date']: x for x in d['days']}; dates = [x['date'] for x in d['days']]
    st = json.loads(STORE.read_text('utf-8'))
    regd = {}
    for rd, ids in st['reg'].items():
        for x in ids: regd[int(float(x))] = rd
    def bk(uid, dt):
        r = regd.get(int(uid))
        if r is None: return 'x'
        return 'n' if (datetime.date.fromisoformat(dt) - datetime.date.fromisoformat(r)).days + 1 <= 7 else 'o'
    regn = collections.Counter({k: len(v) for k, v in st['reg'].items()})
    U = units_of(d); cat_unit = {nm: u for u, ks in U.items() for nm, _ in ks}
    BM = {'new': 'n', 'old': 'o', 'unk': 'x'}
    cash = {dt: {(c, BM[b]): (up, amt) for c, b, up, amt in rows} for dt, rows in st['cash'].items()}
    # 逐笔道具归属（与 item_sources.build 相同的来源合并）
    rec, own = IS.attribute()
    rec = [(dt, c, uid, a, IS.merge_src(src)) for dt, c, uid, a, src in rec]
    ISRC = d.get('item_src') or {}
    RA = collections.defaultdict(float); RU = collections.defaultdict(set)      # (日, 来源或 UNC@分类, 桶) → 金额 / 会员
    for dt, c, uid, a, src in rec:
        if dt not in ISRC: continue
        key = UNC + '@' + ITEM_CATS[c] if src == UNC else src
        b = bk(uid, dt); RA[(dt, key, b)] += a; RU[(dt, key, b)].add(uid)
    # 爆炸现金券奖励（item_sources.BZ_NAME，Evan 2026-12-17）：整天归一个来源；会员 = 当天已使用的爆炸现金券，新/老金额 = 数数该账变按桶汇总
    BZN = getattr(IS, 'BZ_NAME', None); bzid = next((str(t['id']) for t in d['bonus_types'] if t['name'] == BZN), None)
    for dt, o in ISRC.items():
        v = (o.get('amt') or {}).get(BZN) or {}
        if not v or not bzid: continue
        ks = [k for k in v if k != DIFF]; key = (UNC + '@' + BZN) if ks == [UNC] else (ks[0] if ks else None)
        if not key: continue
        for dd, uid, src in IS.BZ_USED:
            if dd == dt: RU[(dt, key, bk(uid, dt))].add(uid)
        for b in 'nox': RA[(dt, key, b)] += cash.get(dt, {}).get((bzid, b), (0, 0.0))[1]
    disp_ids = {u: [i for _, i in ks] for u, ks in U.items()}
    own_cats = {c for (_, c) in own}
    first = next((x for x in dates if (days[x].get('bonus') or 0) > 0), None)    # 看板开始有赠送数据的第一天（之前测试期看板为 0，不拆）
    out = {}; diffs = []; names = list(U)
    extra = set()
    for o in ISRC.values():
        for v in o['amt'].values(): extra |= {k for k in v if k not in (UNC, DIFF) and k not in U}
    names += sorted(extra)
    for dt in dates:
        if not first or dt < first or dt not in st['cash']: continue
        day = days[dt]; bbt = day.get('bonus_by_type', {}); o = ISRC.get(dt)
        # 看板该活动当天金额 / 人数（复刻 ACTU）
        dash = {u: [sum((bbt.get(nm) or {}).get('amt', 0) for nm, _ in ks), sum((bbt.get(nm) or {}).get('n', 0) for nm, _ in ks)] for u, ks in U.items()}
        row = {}
        def cz(u):
            return row.setdefault(u, {'n': [0.0, 0], 'o': [0.0, 0], 'x': [0.0, 0], 'null_n': False})
        item_cats_today = set(o['amt']) if o else set()
        for u, ks in U.items():
            for nm, cid in ks:
                if nm in item_cats_today: continue                      # 由逐笔归属处理
                for b in 'nox':
                    up, amt = cash.get(dt, {}).get((cid, b), (0, 0.0))
                    if up or amt: r = cz(u)[b]; r[0] += amt; r[1] += up
        if o:
            for cat, v in o['amt'].items():
                u = cat_unit[cat]; r = cz(u)
                dash[u] = [(v.get(UNC) or 0) + (v.get(DIFF) or 0), (o.get('nr') or {}).get(cat, 0)]
                for b in 'nox':
                    r[b][0] += RA.get((dt, UNC + '@' + cat, b), 0.0); r[b][1] += len(RU.get((dt, UNC + '@' + cat, b), ()))
            srcs = {k for v in o['amt'].values() for k in v if k not in (UNC, DIFF)}
            for k in srcs:
                r = cz(k); base = dash.get(k, [0, 0])
                dash[k] = [(base[0] if k in U else 0) - sum((bbt.get(nm) or {}).get('amt', 0) for nm, _ in U.get(k, []) if nm in item_cats_today) + sum(v.get(k, 0) for v in o['amt'].values()), (o.get('n') or {}).get(k)]
                for b in 'nox':
                    r[b][0] += RA.get((dt, k, b), 0.0)
                    us = set(RU.get((dt, k, b), ()))
                    if k in disp_ids:                                   # 有自己账变列的活动：人数 = 道具会员 ∪ 自己账变的领取会员（同 item_sources）
                        ids = [i for i in disp_ids[k] if i not in ITEM_CATS]
                        if all(i in own_cats for i in ids):
                            for i in ids: us |= {x for x in own.get((dt, i), ()) if bk(x, dt) == b}
                        else: r['null_n'] = True
                    r[b][1] = len(us)
                if k in disp_ids:                                        # 自己账变列的金额仍来自数数（上面 cash 已加）；人数改为并集，已在上面替换
                    pass
        # 核对
        rec_day = {}; srcs = srcs if o else set()
        for u in set(dash) | set(row):
            r = row.get(u) or {'n': [0.0, 0], 'o': [0.0, 0], 'x': [0.0, 0], 'null_n': False}
            da, dn = dash.get(u, [0, 0])
            sa = r['n'][0] + r['o'][0] + r['x'][0]; sn = r['n'][1] + r['o'][1] + r['x'][1]
            if not da and not sa and not dn and not sn: continue
            nul = r['null_n'] or dn is None
            ea = round(da - sa, 2); en = None if nul else dn - sn
            tol = TOL_AMT * max(1, len(U.get(u, [])))                     # 看板每个彩金类型各自取整：多类型活动（如 幸运翻卡 125+126）允许 0.5×类型数
            ok = abs(ea) <= tol and (en is None or en == 0)
            why = ''
            if not ok and o and u in cat_unit.values():
                cat = next((c for c in item_cats_today if cat_unit[c] == u), None)
                if cat and abs(ea - (o['amt'][cat].get(DIFF) or 0)) <= 1: why = '含差额（报表口径），无逐笔会员'
            if not ok and not why:
                if o and u in srcs and abs(ea) < 1 and not en: why = '道具拆分零头（<1，看板并入最大来源）'
                elif abs(ea) > TOL_AMT and not en: why = '数数金额与看板不同'
                elif en: why = '人数差'
            if not ok: diffs.append((dt, u, round(da, 2), round(sa, 2), ea, dn, sn, why))
            rec_day[u] = [round(r['n'][0], 2), r['n'][1] if not nul else None, round(r['o'][0], 2), r['o'][1] if not nul else None,
                          round(r['x'][0], 2), r['x'][1] if not nul else None, 1 if ok else 0, ea, en]
        a = st['any'].get(dt, {})
        r7 = sum(regn.get(add(dt, -k), 0) for k in range(7))
        out[dt] = {'u': {names.index(u): v for u, v in rec_day.items()}, 'k': [a.get('new', 0), a.get('old', 0), a.get('unk', 0), r7, regn.get(dt, 0)]}
    latest = d['meta'].get('data_through') or dates[-1]
    if latest not in st['cash']: print('WARN NEWOLD_NO_TA', latest, '数数查询还没并入这一天（先跑 pc_query.js + ingest）')
    EXPL = ('含差额（报表口径），无逐笔会员', '道具拆分零头（<1，看板并入最大来源）')   # 已知且可解释：道具差额（报表口径）没有逐笔会员、道具拆分零头；只打印不拦
    bad_latest = [x for x in diffs if x[0] == latest and x[7] not in EXPL]
    res = {'from': first, 'to': max(out) if out else None, 'units': names, 'cols': ['新金额', '新人数', '老金额', '老人数', '未知金额', '未知人数', '核对', '金额差', '人数差'],
           'kcols': ['领奖新用户', '领奖老用户', '领奖未知', '近7天注册', '当日注册'], 'days': out,
           'note': '注册当天=第1天，第1–7天新用户，第8天起老用户；按数数 local_register_time（UTC-6）。'}
    OUTF.write_text(json.dumps(res, ensure_ascii=False, separators=(',', ':')), 'utf-8')
    # 汇报
    unk_amt = sum(v[4] for o2 in out.values() for v in o2['u'].values())
    print(f'NEWOLD 天数 {len(out)}（{res["from"]} ~ {res["to"]}）活动 {len(names)}；未知（无注册时间）金额合计 {unk_amt:,.2f}')
    print(f'核对不平 {len(diffs)} 个活动日（金额差>{TOL_AMT} 或人数差≠0）；最新一天 {latest} 无法解释的差额 {len(bad_latest)} 个')
    print('按原因：', dict(collections.Counter(x[7] for x in diffs)))
    if not quiet:
        for x in diffs: print('NEWOLD_DIFF', *x)
    else:
        for x in diffs[-40:]: print('NEWOLD_DIFF', *x)
    if merge:
        if bad_latest:
            res['days'].pop(latest, None); print('NEWOLD 最新一天核对不平，未写入该天')
        d['newold'] = res
        DATA.write_text(json.dumps(d, ensure_ascii=False, separators=(',', ':')), 'utf-8'); print('NEWOLD_MERGED', len(res['days']), '天')
    return 4 if bad_latest else 0

if __name__ == '__main__':
    a = sys.argv[1:]
    if a[:1] == ['ingest'] and len(a) > 1: sys.exit(ingest(a[1]))
    if a[:1] == ['build']: sys.exit(build('--merge' in a, '--quiet' in a))
    print(__doc__); sys.exit(2)
