"""活动汇总站（betroia-site/data.js）→ data.json 的轻量 site_ctx（只留中文展示信息，不含网址/后台记录ID/HTML）。
由 classify_bonus.apply() 调用，每日更新（raw_to_days / merge_history）自动带入。"""
import re

TZ_RE = re.compile(r'[（(]\s*(墨西哥时间|墨西哥中部时间|UTC[^）)]*|GMT[^）)]*)\s*[）)]')
URL_RE = re.compile(r'https?://\S+')
TAG_RE = re.compile(r'<[^>]+>')


def clean(s, n=None):
    s = TAG_RE.sub('', str(s or ''))
    s = URL_RE.sub('', s)
    s = re.sub(r'[（(]\s*\d{4,}\s*[，,、]\s*', '（', s)   # 去掉道具/记录 ID
    s = re.sub(r'\b\d{5,}\b', '', s)
    s = TZ_RE.sub('', s)
    s = re.sub(r'UTC\s*[−+-]\s*\d+|GMT\s*[−+-]?\s*\d*|墨西哥(中部)?时间', '', s)
    s = re.sub(r'\s+', ' ', s).strip(' ；;，,')
    if n and len(s) > n:
        s = s[:n - 1].rstrip('，,；; ') + '…'
    return s


def build(site, bonus_types=None):
    if not site:
        return None
    acts_src = site.get('activities') or []
    id2name = {a.get('id'): (a.get('name') or '').strip() for a in acts_src}
    logs = []
    for L in site.get('log') or []:
        names = [id2name.get(x) for x in (L.get('acts') or []) if id2name.get(x)]
        lines = [clean(x) for x in (L.get('lines') or []) if clean(x)]
        if not lines:
            lines = [clean(x) for x in (L.get('extra') or []) if clean(x)]
        summ = clean('；'.join(lines[:2]), 120)
        if L.get('note'):
            note = clean(L['note'], 40)
            if note and len(summ) + len(note) < 140:
                summ = summ + '（' + note + '）'
        logs.append({'d': L.get('d'), 'tag': clean(L.get('tag')), 'acts': names, 'summary': summ})
    logs.sort(key=lambda x: (x['d'] or ''), reverse=True)

    acts = {}
    for a in acts_src:
        nm = (a.get('name') or '').strip()
        if not nm:
            continue
        closed = None
        if a.get('status') == 'ended':
            for L in logs:
                if nm in L['acts'] and '下线' in (L['tag'] or ''):
                    closed = {'d': L['d'], 'summary': L['summary']}
                    break
        acts[nm] = {
            'status': a.get('status'), 'cat': clean(a.get('cat')), 'period': clean(a.get('period'), 60),
            'summary': clean(a.get('summary'), 80), 'wager': clean(a.get('wager')) or None,
            'closed_date': closed['d'] if closed else None, 'closed_note': closed['summary'] if closed else None,
            'ledger': [str((l.get('id') if isinstance(l, dict) else l) or '').strip() for l in a.get('ledger') or []],
        }
    # 看板彩金类型名与活动站名不一致时，按唯一账变ID补别名
    for t in bonus_types or []:
        nm, tid = t.get('display') or t.get('name'), str(t.get('id') or '')
        if not nm or nm in acts or not tid:
            continue
        hit = [k for k, v in acts.items() if tid in v['ledger']]
        if len(hit) == 1:
            acts[nm] = dict(acts[hit[0]], alias_of=hit[0])
    for v in acts.values():
        v.pop('ledger', None)
    return {'updated': clean((site.get('site') or {}).get('updated')) or None, 'acts': acts, 'logs': logs}
