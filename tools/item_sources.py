#!/usr/bin/env python3
"""道具来源拆分 — split 「存款优惠道具奖励」(bill 54) and 「游戏免费道具」(bill 83) of Mexico date D by the activity that granted the item.

Inputs (config backend, fetched read-only on Evan's PC by private/query_item_sources.js, kept in private/item_cache/, never committed):
  items_<day>.json  道具使用记录 granted on day (D-2, D-1, D)       rr_<D>.json  奖励发放记录 bill 54/83 rows of D
Attribution (validated 2026-12-09 on 12-08):
  every 54 / 83 ledger row → the same user's most recently used item of the matching type (54: 充值百分比 item_type 1;
  83: Casino free spins item_type 6) with used_time <= receive_time + 5 s → that item's grant source:
  活动发放（[a_type]活动名） → 活动名 (config-backend name); 幸运转盘 prizes are traced back to the wheel ticket that produced them
  (ticket from 扭蛋活动 / 新人七日签到 → that activity); 数数发放 / 后台手动 / 来源为空 / no matching item → CRM发送.
Only per-day aggregated amounts are written to private/data/data.json → item_src[D] = {bill name: {source: integer MXN}}; the integers\n(largest-remainder rounding) add up exactly to the board column of that day.

  python3 tools/item_sources.py need <D>                print node args for the missing / stale cache files (exit 1 if any)
  python3 tools/item_sources.py compute <D> [--dry]     compute + reconcile with the board column; merge into data.json only when it reconciles
  python3 tools/item_sources.py status                  list days that have item_src
Re-running compute for the same D replaces only item_src[D]; other days are never touched.
"""
import json, sys, re, calendar, datetime, pathlib, collections, time
ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / 'private' / 'data' / 'data.json'
CACHE = ROOT / 'private' / 'item_cache'
BILLS = {54: '存款优惠道具奖励', 83: '游戏免费道具', 39: '现金道具奖励'}   # 39 added 2026-12-09 (Evan)
ORDER = ['幸运转盘', '扭蛋活动', '新人七日签到', '循环七日签到']   # fixed sub-columns; other activity names (older days) follow; CRM发送 is always last
CRM = 'CRM发送'
TOL = 1.0          # MXN: 奖励发放记录 total vs board column (board keeps integer amounts)
UNMATCHED_WARN = 0.02
def ts(day): Y, M, D = map(int, day.split('-')); return calendar.timegm((Y, M, D, 6, 0, 0))
def shift(day, n): return (datetime.date.fromisoformat(day) + datetime.timedelta(days=n)).isoformat()
def fresh(fp, day):
    if not fp.exists(): return False
    try: return json.loads(fp.read_text('utf-8')).get('fetched_at', 0) >= ts(day) + 86400   # fetched after the target day closed
    except Exception: return False
def need(D):
    items = [d for d in (shift(D, -2), shift(D, -1), D) if not fresh(CACHE / f'items_{d}.json', D)]
    rr = not fresh(CACHE / f'rr_{D}.json', D)
    return items, rr
def load_items(days):
    recs = []
    for d in days:
        j = json.loads((CACHE / f'items_{d}.json').read_text('utf-8'))
        if len(j['rows']) != j['total']: raise SystemExit(f'items_{d}: {len(j["rows"])} rows of {j["total"]}')
        c = {k: i for i, k in enumerate(j['cols'])}; N = j['names']
        for r in j['rows']:
            recs.append({k: r[i] for k, i in c.items()} | {'gsn': N[r[c['gsn']]]})
    return recs
def src(r):
    if r['grant_source'] == 4: return CRM                                        # 数数发放
    m = re.search(r'\[\d+\]\s*([^）)]+)', r['gsn'] or '')
    return m.group(1).strip() if (r['grant_source'] == 1 and m) else CRM        # 后台手动 / 来源为空 → CRM发送
def compute(D):
    recs = load_items([shift(D, -2), shift(D, -1), D])
    rj = json.loads((CACHE / f'rr_{D}.json').read_text('utf-8'))
    if len(rj['rows']) != rj['total']: raise SystemExit(f'rr_{D}: {len(rj["rows"])} rows of {rj["total"]}')
    rc = {k: i for i, k in enumerate(rj['cols'])}; rr = [{k: r[i] for k, i in rc.items()} for r in rj['rows']]
    st = ts(D)
    if any(not (st <= x['receive_time'] <= st + 86399) for x in rr): raise SystemExit(f'rr_{D}: rows outside the day')
    tk = collections.defaultdict(list)                                           # wheel tickets by (user, prize item id)
    for t in recs:
        if t['kind'] == 'wt' and t['wt_prize']: tk[(t['user_id'], t['wt_prize'])].append(t)
    used_t, O = set(), {}
    for r in sorted(recs, key=lambda r: r['create_time']):
        if not (r['item_type'] in (1, 6, 11) or r['grant_source'] == 1): continue
        s = src(r)
        if s == '幸运转盘':
            best = None
            for t in tk.get((r['user_id'], r['cfg_id']), []):
                if id(t) in used_t: continue
                d = r['create_time'] - t['used_time']
                if -5 <= d <= 600 and (best is None or d < best[0]): best = (d, t)
            if best: used_t.add(id(best[1])); s = src(best[1])
        O[id(r)] = s
    out, chk = {}, {}
    for bill, pred in ((54, lambda r: r['item_type'] == 1), (83, lambda r: r['item_type'] == 6 and r['kind'] == 'cas'), (39, lambda r: r['item_type'] == 11)):
        byu = collections.defaultdict(list)
        for r in recs:
            if pred(r) and r['used_time'] > 0: byu[r['user_id']].append(r)
        for v in byu.values(): v.sort(key=lambda r: r['used_time'])
        A = collections.defaultdict(float); un = 0.0; tot = 0.0
        for x in rr:
            if x['bill_type'] != bill: continue
            tot += x['point']
            c = [r for r in byu.get(x['uid'], []) if r['used_time'] <= x['receive_time'] + 5]
            if not c: un += x['point']; A[CRM] += x['point']; continue
            A[O.get(id(c[-1]), src(c[-1]))] += x['point']
        keys = [k for k in ORDER if k in A] + sorted(k for k in A if k not in ORDER and k != CRM) + ([CRM] if CRM in A else [])
        out[BILLS[bill]] = {k: round(A[k], 2) for k in keys}
        chk[BILLS[bill]] = {'total': round(tot, 2), 'unmatched': round(un, 2)}
    return out, chk
def main():
    a = sys.argv[1:]; cmd = a[0] if a else ''
    if cmd == 'status':
        d = json.loads(DATA.read_text('utf-8')); print(sorted(d.get('item_src', {}))); return 0
    if cmd not in ('need', 'compute') or len(a) < 2: print(__doc__); return 2
    D = a[1]; datetime.date.fromisoformat(D)
    if cmd == 'need':
        items, rr = need(D)
        if not items and not rr: print('CACHE_OK', D); return 0
        print('NODE_ARGS', (D if rr else '-'), (','.join(items) if items else '-'), '--map' if not (CACHE / 'map.json').exists() else ''); return 1
    items, rr = need(D)
    if items or rr: print('ERROR 缺少或过期的缓存：', items, 'rr' if rr else ''); return 1
    t0 = time.time(); out, chk = compute(D)
    d = json.loads(DATA.read_text('utf-8')); day = next((x for x in d['days'] if x['date'] == D), None)
    if day is None: print('ERROR 看板没有该日期', D); return 1
    bad = []
    for nm, v in out.items():
        board = day.get('bonus_by_type', {}).get(nm, {}).get('amt', 0) or 0; s = round(sum(v.values()), 2)
        c = chk[nm]; c['board'] = board; c['sum'] = s
        if abs(s - c['total']) > 0.005: bad.append(f'{nm} 子列合计 {s} ≠ 奖励发放记录 {c["total"]}')
        if abs(c['total'] - board) > TOL: bad.append(f'{nm} 奖励发放记录 {c["total"]} ≠ 看板 {board}（差 {c["total"]-board:+.2f}）')
        if c['total'] and c['unmatched'] / c['total'] > UNMATCHED_WARN: print(f'WARN {nm} 未匹配道具 {c["unmatched"]:.2f}（{c["unmatched"]/c["total"]*100:.1f}%）计入 CRM发送')
        print(f'{D} {nm} 看板 {board:,.2f} 记录 {c["total"]:,.2f} 子列合计 {s:,.2f} | ' + ' '.join(f'{k} {x:,.2f}' for k, x in v.items()))
    # 每日对账（Evan 2026-12-09）：① 三类各自子列合计 == 该类原始总额（到分）；② 整体：三类子列总和 == 三类原始总额之和，且与看板三列之和相差不超过取整容差
    g_sub = round(sum(chk[n]['sum'] for n in chk), 2); g_tot = round(sum(chk[n]['total'] for n in chk), 2); g_board = sum(chk[n]['board'] for n in chk)
    if abs(g_sub - g_tot) > 0.005: bad.append(f'整体 子列总和 {g_sub} ≠ 原始总额 {g_tot}')
    if abs(g_tot - g_board) > TOL * len(chk): bad.append(f'整体 原始总额 {g_tot} ≠ 看板 {g_board}（差 {g_tot-g_board:+.2f}）')
    print(f'CHECK 整体 子列总和 {g_sub:,.2f} 原始总额 {g_tot:,.2f} 看板 {g_board:,.2f} -> ' + ('OK' if not bad else 'FAIL'))
    print(f'compute {time.time()-t0:.1f}s')
    if bad:
        for b in bad: print('FAIL', b)
        print('未写入：对账不通过'); return 3
    pub = {}
    for nm, v in out.items():   # 看板列为整数：按最大余数法取整，使子列之和严格等于看板该列（对账已保证差额 <= 1 MXN）
        board = int(round(chk[nm]['board'])); s = sum(v.values()); sc = board / s if s else 0
        raw = {k: x * sc for k, x in v.items()}; iv = {k: int(x // 1) for k, x in raw.items()}; left = board - sum(iv.values())
        for k in sorted(raw, key=lambda k: -(raw[k] - iv[k]))[:max(0, left)]: iv[k] += 1
        if sum(iv.values()) != board: print('FAIL', nm, '取整后合计', sum(iv.values()), '≠ 看板', board); return 3
        pub[nm] = iv
    print('PUBLISH', json.dumps(pub, ensure_ascii=False))
    if '--dry' in a: print('DRY_RUN ok（未写入）'); return 0
    d.setdefault('item_src', {})[D] = pub
    DATA.write_text(json.dumps(d, ensure_ascii=False, separators=(',', ':')), 'utf-8')
    print('MERGED item_src', D); return 0
sys.exit(main())
