#!/usr/bin/env python3
"""Build index.html: public lock screen + AES-GCM ciphertext of the whole dashboard.

  DASHBOARD_PASSWORD=... python3 tools/build.py          -> index.html (encrypted)
  python3 tools/build.py --dev private/dev.html           -> UNENCRYPTED preview, only allowed under private/

Crypto: PBKDF2-HMAC-SHA256 (ITER rounds, 16-byte random salt created once and kept in
private/salt.b64 + embedded in index.html) -> 256-bit key -> AES-256-GCM, fresh random 96-bit IV per build.
Payload = gzip(JSON{meta,shell,css,js,data}).
"""
import os, sys, json, gzip, base64, hashlib, secrets, re
from pathlib import Path
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ROOT = Path(__file__).resolve().parent.parent
PRIV = ROOT / 'private'
ITER = 1_000_000
AAD = 'betroia-dashboard-v1'
b64 = lambda b: base64.b64encode(b).decode()

def load_payload():
    data = json.loads((PRIV / 'data' / 'data.json').read_text('utf-8'))
    di_path = PRIV / 'data' / 'daily_insights.json'
    if di_path.exists():
        try:
            data['daily_insights'] = json.loads(di_path.read_text('utf-8'))
        except Exception:
            pass
    return {
        'meta': data.get('meta', {}),
        'shell': (PRIV / 'app' / 'shell.html').read_text('utf-8'),
        'css': (PRIV / 'app' / 'app.css').read_text('utf-8'),
        'js': (PRIV / 'app' / 'app.js').read_text('utf-8'),
        'data': data,
    }

def get_salt():
    f = PRIV / 'salt.b64'
    if f.exists():
        return base64.b64decode(f.read_text().strip())
    salt = secrets.token_bytes(16)
    PRIV.mkdir(exist_ok=True)
    f.write_text(b64(salt))
    return salt

def derive(password, salt):
    return hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt, ITER, 32)

def encrypt(payload, password):
    salt = get_salt()
    key = derive(password, salt)
    iv = secrets.token_bytes(12)
    raw = gzip.compress(json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8'), 9, mtime=0)
    ct = AESGCM(key).encrypt(iv, raw, AAD.encode())
    return {'v': 1, 'kdf': 'PBKDF2-SHA256', 'iter': ITER, 'salt': b64(salt), 'iv': b64(iv), 'aad': AAD, 'alg': 'AES-256-GCM', 'z': 'gzip', 'ct': b64(ct)}

def decrypt(enc, password):
    key = derive(password, base64.b64decode(enc['salt']))
    raw = AESGCM(key).decrypt(base64.b64decode(enc['iv']), base64.b64decode(enc['ct']), enc['aad'].encode())
    return json.loads(gzip.decompress(raw).decode('utf-8'))

def main():
    tpl = (ROOT / 'tools' / 'lock.template.html').read_text('utf-8')
    if len(sys.argv) >= 3 and sys.argv[1] == '--dev':
        out = Path(sys.argv[2]).resolve()
        assert PRIV in out.parents, 'dev (plaintext) output must be inside private/'
        pl = json.dumps(load_payload(), ensure_ascii=False).replace('</', '<\\/')
        html = tpl.replace('/*ENC*/', '{"salt":"AA==","iter":1}').replace('<!--DEV-->', '<script>window.__boot(%s)</script>' % pl)
        html = html.replace('<head>', '<head><base href="%s">' % os.path.relpath(ROOT, out.parent).replace(os.sep, '/') + '/', 1)
        out.write_text(html, 'utf-8')
        print('dev plaintext preview ->', out)
        return
    pw = os.environ.get('DASHBOARD_PASSWORD')
    if not pw:
        sys.exit('DASHBOARD_PASSWORD env var is required')
    payload = load_payload()
    stamp = hashlib.sha256((json.dumps(payload, sort_keys=True, ensure_ascii=False) + (ROOT / 'tools' / 'lock.template.html').read_text('utf-8')
                            + hashlib.sha256(derive(pw, get_salt())).hexdigest()).encode()).hexdigest()
    sf = PRIV / 'last_build.sha256'
    if '--force' not in sys.argv and sf.exists() and sf.read_text().strip() == stamp and (ROOT / 'index.html').exists():
        print('inputs unchanged, index.html kept')
        return
    enc = encrypt(payload, pw)
    build_id = hashlib.sha256(enc['ct'].encode()).hexdigest()[:12]
    html = tpl.replace('/*ENC*/', json.dumps(enc, separators=(',', ':'))).replace('__BUILD__', build_id)
    # sanity: nothing from the plaintext may leak into the public file
    data = json.loads((PRIV / 'data' / 'data.json').read_text('utf-8'))
    d0 = data['days'][0]
    for needle in ['"depAmt"', '充值金额', str(d0['depAmt']), str(d0['bet']), pw]:
        assert needle not in html, 'plaintext leak: ' + needle
    # round-trip self-test
    assert decrypt(enc, pw)['data']['days'][0]['date'] == d0['date']
    (ROOT / 'index.html').write_text(html, 'utf-8')
    (ROOT / 'version.json').write_text(json.dumps({'v': build_id}) + '\n', 'utf-8')   # read by the page to detect a newer build
    sf.write_text(stamp)
    print('index.html written, %d bytes, ciphertext %d bytes' % (len(html), len(enc['ct'])))

if __name__ == '__main__':
    main()
