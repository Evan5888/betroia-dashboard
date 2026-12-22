#!/usr/bin/env python3
"""Classify each bonus_types entry as long / limited / manual / ended(下线) (人工调整: 后台赠送, 扣除余额 by ID).

Source of truth, in order:
  1. Betroia活动汇总 (data.js) status + start/end, matched by 彩金类型.ID (ledger)
  2. A limited activity whose end date is already past data_through becomes ended
  3. If several site activities share one ID, a still-running limited or any long
     activity wins over ended ones (e.g. 竞标赛奖励)
  4. Types with no site match: infer from payout dates (ongoing → long;
     short burst then silence → ended). Marked life_uncertain=True.

Storage keys stay as 彩金类型.名称. Display names and sort order are applied
by activity_names.py (config-backend activity name via ledger ID).

  python3 tools/classify_bonus.py            # write private/data/data.json
  python3 tools/classify_bonus.py --dry-run  # print only
"""
from __future__ import annotations

import json
import os
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

LIFE_LONG, LIFE_LIMITED, LIFE_ENDED, LIFE_MANUAL = 'long', 'limited', 'ended', 'manual'
LABEL = {LIFE_LONG: '长期', LIFE_LIMITED: '限时', LIFE_ENDED: '下线', LIFE_MANUAL: '人工'}
# 人工调整（不是活动）：按 彩金类型.ID 固定归类，优先于下面的自动判定（Evan 2026-12-08）
MANUAL_IDS = {'8': '后台赠送', '1000': '扣除余额'}
MANUAL_NAMES = set(MANUAL_IDS.values())
# 固定按限时归类（Evan 2026-12-22：「厂商活动改为限时」），优先于活动站自动判定
FORCE_LIMITED_NAMES = {'厂商活动奖励'}
SILENCE_DAYS = 14  # no payout for this long after a short campaign → ended

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / 'private' / 'data' / 'data.json'


def activity_data_paths():
    env = os.environ.get('BETROIA_ACTIVITY_DATA')
    return [p for p in [
        Path(env) if env else None,
        Path('/workspace/betroia-site/data.js'),
        Path('/workspace/betroia-activity/data.js'),
        ROOT.parent / 'betroia-site' / 'data.js',
    ] if p]


def load_site():
    for p in activity_data_paths():
        if p.is_file():
            text = p.read_text('utf-8')
            i = text.find('window.BETROIA_DATA')
            if i < 0:
                i = text.find('{')
            else:
                i = text.index('{', i)
            data, _ = json.JSONDecoder().raw_decode(text, i)
            return data, p
    return None, None


def parse_day(s):
    if not s:
        return None
    s = str(s).strip()
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d', '%Y/%m/%d'):
        try:
            return datetime.strptime(s[:len(fmt.replace('%Y','YYYY').replace('%m','MM').replace('%d','DD').replace('%H','HH').replace('%M','MM').replace('%S','SS'))], fmt).date()
        except ValueError:
            continue
    # fallback: leading YYYY-MM-DD
    try:
        return date.fromisoformat(s[:10].replace('/', '-'))
    except ValueError:
        return None


def still_running(act, through: date) -> bool:
    if act.get('status') == 'ended':
        return False
    end = parse_day(act.get('end') or act.get('closed'))
    if act.get('status') == 'limited':
        if end is None:
            return True
        return through <= end  # still running on the end calendar day
    if act.get('status') == 'long':
        return True
    return False


def payout_span(days, name):
    first = last = None
    for r in days:
        x = (r.get('bonus_by_type') or {}).get(name) or {}
        if (x.get('amt') or 0) or (x.get('n') or 0):
            d = r['date']
            if first is None:
                first = d
            last = d
    return first, last


def classify_types(d, site, site_path):
    """Mutate bonus_types in place. Returns list of result dicts."""
    through_s = (d.get('meta') or {}).get('data_through') or (d['days'][-1]['date'] if d.get('days') else None)
    through = date.fromisoformat(through_s) if through_s else date.today()
    by_id = defaultdict(list)
    if site:
        for a in site.get('activities') or []:
            for led in a.get('ledger') or []:
                lid = str((led.get('id') if isinstance(led, dict) else led) or '').strip()
                if lid and lid not in ('—', '-', 'None'):
                    by_id[lid].append(a)

    out = []
    for t in d.get('bonus_types') or []:
        tid = str(t.get('id') or '').strip()
        name = t['name']
        first, last = payout_span(d.get('days') or [], name)
        last_d = date.fromisoformat(last) if last else None
        first_d = date.fromisoformat(first) if first else None
        acts = by_id.get(tid) or []
        uncertain = False
        src = ''
        life, life_end = None, None

        if name in FORCE_LIMITED_NAMES:
            life = LIFE_LIMITED
            src = '固定按限时（Evan 2026-12-22 指定厂商活动归限时）'
        elif tid in MANUAL_IDS or name in MANUAL_NAMES:
            life = LIFE_MANUAL
            src = f'人工调整（彩金类型.ID {tid}，后台人工加减调整，不属于活动）'
        elif acts:
            running_lim = [a for a in acts if a.get('status') == 'limited' and still_running(a, through)]
            longs = [a for a in acts if a.get('status') == 'long' and still_running(a, through)]
            expired_lim = [a for a in acts if a.get('status') == 'limited' and not still_running(a, through)]
            ended = [a for a in acts if a.get('status') == 'ended']
            if longs:
                life = LIFE_LONG
                names = '、'.join(a['name'] for a in longs)
                src = f'活动站长期（账变ID {tid} → {names}）'
            elif running_lim:
                life = LIFE_LIMITED
                ends = [parse_day(a.get('end')) for a in running_lim]
                ends = [e for e in ends if e]
                life_end = max(ends).isoformat() if ends else None
                names = '、'.join(f"{a['name']}（至 {a.get('end') or '未标明'}）" for a in running_lim)
                src = f'活动站限时进行中（账变ID {tid} → {names}）'
            elif expired_lim or ended:
                life = LIFE_ENDED
                closed = []
                for a in expired_lim + ended:
                    closed.append(str(a.get('end') or a.get('closed') or ''))
                names = '、'.join(a['name'] for a in expired_lim + ended)
                extra = '；'.join(x for x in closed if x)
                src = f'活动站已下线/已结束（账变ID {tid} → {names}' + (f'，{extra}' if extra else '') + '）'
                if last:
                    src += f'；明细最后发放 {last}'
            else:
                life = LIFE_LONG
                uncertain = True
                src = f'活动站有账变ID {tid} 但状态无法判定，暂按长期'
        else:
            uncertain = True
            if last_d and first_d and (last_d - first_d).days <= SILENCE_DAYS and (through - last_d).days > SILENCE_DAYS:
                life = LIFE_ENDED
                src = f'活动站无对应账变ID；发放仅 {first}～{last}，之后超过 {SILENCE_DAYS} 天无发放，按下线'
            elif last_d and (through - last_d).days <= SILENCE_DAYS:
                life = LIFE_LONG
                src = f'活动站无对应账变ID；明细持续发放至 {last}，按长期'
            elif last_d:
                # occasional standing type (e.g. 后台赠送)
                life = LIFE_LONG
                src = f'活动站无对应账变ID；发放跨度 {first}～{last}（非短期限时），按长期（后台类型）'
            else:
                life = LIFE_LONG
                src = '活动站无对应账变ID且无发放记录，新类型默认长期'
        t['life'] = life
        if life_end:
            t['life_end'] = life_end
        elif 'life_end' in t:
            del t['life_end']
        t['life_uncertain'] = bool(uncertain)
        out.append({
            'id': tid, 'name': name, 'life': life, 'label': LABEL[life],
            'life_end': life_end, 'uncertain': uncertain, 'src': src,
            'first': first, 'last': last,
        })
    return out


def apply(d):
    site, path = load_site()
    results = classify_types(d, site, path)
    import activity_names
    activity_names.annotate(d, site, path)
    import site_ctx
    ctx = site_ctx.build(site, d.get('bonus_types'))
    if ctx:
        d['site_ctx'] = ctx
    return results, path


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--data', default=str(DATA))
    args = ap.parse_args()
    p = Path(args.data)
    if not p.exists():
        sys.exit(f'ERROR: {p} 不存在')
    d = json.loads(p.read_text('utf-8'))
    results, src = apply(d)
    print(f'活动站: {src or "未找到 data.js"}')
    print(f'data_through: {(d.get("meta") or {}).get("data_through")}')
    for r in results:
        flag = '  [待确认]' if r['uncertain'] else ''
        end = f'  至{r["life_end"]}' if r['life_end'] else ''
        print(f'  {r["id"] or "—":5} {r["name"]:16} → {r["label"]}{end}{flag}  | {r["src"]}')
    if args.dry_run:
        return
    # keep compact json like add_day.save
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import add_day
    add_day.DATA = p
    errs, warns = add_day.check(d)
    for w in warns:
        print('WARN', w)
    if errs:
        for e in errs:
            print('ERROR', e)
        sys.exit('classify_bonus: 校验失败，未写入')
    add_day.save(d)
    print(f'已写入 {p} （{len(results)} 个彩金类型）')


if __name__ == '__main__':
    main()
