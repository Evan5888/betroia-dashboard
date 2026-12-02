#!/usr/bin/env python3
"""Deep-compare two data.json files (ignores meta.updated_at). Prints every difference; exit 1 if any."""
import sys, json
def walk(a, b, path, out):
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b), key=str):
            if k not in a: out.append((path + '/' + str(k), '<missing>', b[k]))
            elif k not in b: out.append((path + '/' + str(k), a[k], '<missing>'))
            else: walk(a[k], b[k], path + '/' + str(k), out)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b): out.append((path + '[len]', len(a), len(b)))
        for i, (x, y) in enumerate(zip(a, b)): walk(x, y, f'{path}[{i}]', out)
    else:
        if a != b or type(a) != type(b) and not (isinstance(a, (int, float)) and isinstance(b, (int, float))): out.append((path, a, b))
a, b = (json.load(open(p, encoding='utf-8')) for p in sys.argv[1:3])
def strip(o):   # null == missing (the page treats both as "not available yet")
    if isinstance(o, dict): return {k: strip(v) for k, v in o.items() if v is not None}
    if isinstance(o, list): return [strip(v) for v in o]
    return o
for d in (a, b):
    for k in ('updated_at', 'data_through'): d.get('meta', {}).pop(k, None)
a, b = strip(a), strip(b)
out = []; walk(a, b, '', out)
def n(o):
    cnt = 0
    def f(x):
        nonlocal cnt
        if isinstance(x, dict): [f(v) for v in x.values()]
        elif isinstance(x, list): [f(v) for v in x]
        else: cnt += 1
    f(o); return cnt
print('values compared:', n(a), '| differences:', len(out))
for p, x, y in out[:60]: print(' ', p, repr(x)[:80], '!=', repr(y)[:80])
sys.exit(1 if out else 0)
