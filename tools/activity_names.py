#!/usr/bin/env python3
"""Map 彩金类型.ID → 配置后台活动名 (Betroia活动汇总 data.js) and set sort order.

Storage keys in data.json stay as 彩金类型.名称 (data-backend ledger names).
Display and ordering use:
  - display: config-backend activity name when the ledger ID maps uniquely
  - source: 'config' if the ID appears on a config-backend activity, else 'ledger'
  - cfg_order: index in data.js activities (config first); ledger-only = 10000+

If several config activities share one ledger ID, display stays the ledger name
and name_ambiguous=True (still source=config, ordered at the first matching activity).
Several ledgers that belong to one activity share the same display name; the UI merges them.

赠送构成：annotate() 还给每个类型写 bucket（充值类活动赠送 / 非充值类活动赠送 / 道具奖励 / 佣金赠送），规则见 BUCKET_BY_ID，新类型默认非充值类。
"""
from __future__ import annotations

from collections import defaultdict

# classify_bonus.load_site has the same path list
import classify_bonus


# 赠送构成四类（Evan 2026-12-05 确认）。按彩金类型.ID 归类；未列出的新类型一律默认「非充值类活动赠送」。
B_DEP, B_NON, B_ITEM, B_COMM = '充值类活动赠送', '非充值类活动赠送', '道具奖励', '佣金赠送'
BUCKET_BY_ID = {
    '12': B_DEP,    # 新首充活动
    '54': B_DEP,    # 存款优惠道具奖励
    '90': B_DEP,    # 连续充值奖励
    '10030': B_DEP, # 爆炸现金券奖励（特殊存送券，Evan 2026-12-17）
    '83': B_ITEM,   # 游戏免费道具
    '39': B_ITEM,   # 现金道具奖励
    '113': B_COMM,  # 团队代理
    '114': B_COMM,  # 双向邀请佣金
    '112': B_COMM,  # 代理宝箱
}


def site_by_ledger(site):
    """ledger id -> list of (cfg_order, activity_name, status)."""
    out = defaultdict(list)
    if not site:
        return out
    for i, act in enumerate(site.get('activities') or []):
        name = (act.get('name') or '').strip()
        if not name:
            continue
        for led in act.get('ledger') or []:
            lid = str(led.get('id') or '').strip()
            if lid:
                out[lid].append((i, name, act.get('status') or ''))
    return out


def annotate(d, site=None, site_path=None):
    """Mutate bonus_types in place. Returns (results, site_path)."""
    if site is None:
        site, site_path = classify_bonus.load_site()
    by = site_by_ledger(site)
    results = []
    ledger_seq = 0
    for t in d.get('bonus_types') or []:
        lid = str(t.get('id') or '').strip()
        ledger_name = t.get('name') or ''
        hits = by.get(lid) or []
        names = []
        for _, n, _ in hits:
            if n not in names:
                names.append(n)
        if len(names) == 1:
            t['display'] = names[0]
            t['source'] = 'config'
            t['cfg_order'] = min(i for i, n, _ in hits)
            t.pop('name_ambiguous', None)
            flag = ''
        elif len(names) > 1:
            t['display'] = ledger_name
            t['source'] = 'config'
            t['cfg_order'] = min(i for i, n, _ in hits)
            t['name_ambiguous'] = True
            flag = 'ambiguous:' + '、'.join(names)
        else:
            t['display'] = ledger_name
            t['source'] = 'ledger'
            t['cfg_order'] = 10000 + ledger_seq
            ledger_seq += 1
            t.pop('name_ambiguous', None)
            flag = 'ledger-only'
        t['bucket'] = BUCKET_BY_ID.get(lid, B_NON)
        results.append({
            'id': lid, 'ledger': ledger_name, 'display': t['display'],
            'source': t['source'], 'cfg_order': t['cfg_order'],
            'flag': flag,
        })
    return results, site_path


def apply(d):
    site, path = classify_bonus.load_site()
    results, _ = annotate(d, site, path)
    return results, path
