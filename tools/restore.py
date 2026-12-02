#!/usr/bin/env python3
"""Rebuild private/ (plaintext data + app sources) from the encrypted index.html. Needs DASHBOARD_PASSWORD.
Use after the box was replaced / the private folder was lost."""
import os, re, sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import build
pw = os.environ.get('DASHBOARD_PASSWORD') or sys.exit('DASHBOARD_PASSWORD required')
html = (build.ROOT / 'index.html').read_text('utf-8')
enc = json.loads(re.search(r'<script type="application/json" id="enc">(.*?)</script>', html, re.S).group(1))
p = build.decrypt(enc, pw)
(build.PRIV / 'data').mkdir(parents=True, exist_ok=True); (build.PRIV / 'app').mkdir(parents=True, exist_ok=True)
(build.PRIV / 'data' / 'data.json').write_text(json.dumps(p['data'], ensure_ascii=False, separators=(',', ':')), 'utf-8')
(build.PRIV / 'app' / 'shell.html').write_text(p['shell'], 'utf-8')
(build.PRIV / 'app' / 'app.css').write_text(p['css'], 'utf-8')
(build.PRIV / 'app' / 'app.js').write_text(p['js'], 'utf-8')
(build.PRIV / 'salt.b64').write_text(enc['salt'])
print('restored private/ from index.html')
