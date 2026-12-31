#!/usr/bin/env python3
"""Rebuild private/ (plaintext data + app sources) from the encrypted index.html. Needs DASHBOARD_PASSWORD.
Use after the box was replaced / the private folder was lost.

Restore raw data backups without a password:
  python3 tools/restore.py --raw-backups <directory with downloaded zips> --target /workspace/dash-raw
"""
def restore_raw_backups(source, target):
    """Restore raw history from Library zips. Validate the complete selection before writing."""
    import json
    import zipfile
    from pathlib import Path, PurePosixPath

    source, target = Path(source).resolve(), Path(target).resolve()
    if not source.is_dir():
        raise SystemExit(f"ERROR: backup directory not found: {source}")

    def fail(msg):
        raise SystemExit(f"ERROR: {msg}")

    groups = {}
    for path in sorted(source.glob("*.zip")):
        with zipfile.ZipFile(path) as zf:
            if "MANIFEST.json" not in zf.namelist():
                continue
            meta = json.loads(zf.read("MANIFEST.json"))
        kind = meta.get("kind")
        if kind == "month":
            key = (kind, meta["month"])
        elif kind == "vendor":
            key = (kind, meta["group"])
        elif kind == "baseline":
            key = (kind, tuple(meta.get("folders", [])))
        else:
            continue
        groups.setdefault(key, []).append({
            "path": path, "meta": meta,
            "time": str(meta.get("backed_up_at", ""))[:19],
            "split": "part" in meta,
        })
    if not groups:
        fail(f"no raw backup zips found in {source}")

    selected = []
    ignored = []
    for key, records in sorted(groups.items(), key=lambda x: str(x[0])):
        records.sort(key=lambda r: (r["time"], r["meta"].get("generation", "")))
        latest = records[-1]
        newest_time = latest["time"]
        tied = [r for r in records if r["time"] == newest_time]
        layouts = {(r["split"], r["meta"].get("generation")) for r in tied}
        if len(layouts) > 1:
            fail(f"ambiguous backups with the same time for {key}: {', '.join(r['path'].name for r in tied)}")
        if not latest["split"]:
            chosen = [latest]
        elif "parts" in latest["meta"]:
            generation = latest["meta"].get("generation")
            names = latest["meta"].get("part_names", [])
            count = latest["meta"]["parts"]
            if len(names) != count or len(set(names)) != count:
                fail(f"invalid split manifest: {latest['path'].name}")
            by_name = {r["path"].name: r for r in records}
            chosen = []
            for i, name in enumerate(names, 1):
                r = by_name.get(name)
                if r is None:
                    fail(f"missing split backup: {name}")
                m = r["meta"]
                if (m.get("generation") != generation or m.get("part") != i
                        or m.get("parts") != count or m.get("part_names") != names):
                    fail(f"split backups come from different backup runs: {name}")
                chosen.append(r)
        else:
            # Older vendor split backups recorded only the part number.
            chosen = sorted((r for r in records if r["split"]), key=lambda r: r["meta"]["part"])
            if [r["meta"]["part"] for r in chosen] != list(range(1, len(chosen) + 1)):
                fail(f"missing split backup for {key}")
        selected.extend(chosen)
        ignored.extend(r for r in records if all(r is not c for c in chosen))

    planned = {}
    folders = set()

    def safe_path(name):
        rel = PurePosixPath(name)
        if not name or rel.is_absolute() or ".." in rel.parts or "\\" in name:
            fail(f"unsafe path in backup: {name}")
        dest = target.joinpath(*rel.parts)
        if not dest.resolve().is_relative_to(target):
            fail(f"unsafe path in backup: {name}")
        return dest

    for r in selected:
        path, meta = r["path"], r["meta"]
        folders.update(meta.get("folders", []))
        with zipfile.ZipFile(path) as zf:
            bad = zf.testzip()
            if bad is not None:
                fail(f"corrupt zip entry: {path.name}: {bad}")
            names = zf.namelist()
            if len(names) != len(set(names)):
                fail(f"duplicate zip entries: {path.name}")
            expected = {e["path"]: e["bytes"] for e in meta.get("files", [])}
            actual = {i.filename for i in zf.infolist()
                      if not i.is_dir() and i.filename not in ("README.md", "MANIFEST.json")}
            if actual != set(expected):
                fail(f"zip contents differ from manifest: {path.name}")
            for name in sorted(actual):
                dest = safe_path(name)
                data = zf.read(name)
                if len(data) != expected[name]:
                    fail(f"file size differs from manifest: {path.name}: {name}")
                if name in planned:
                    fail(f"duplicate raw file across backups: {name}")
                if dest.exists():
                    if not dest.is_file() or dest.read_bytes() != data:
                        fail(f"target already contains a different file: {dest}")
                planned[name] = path

    for folder in sorted(folders):
        safe_path(folder).mkdir(parents=True, exist_ok=True)
    target.mkdir(parents=True, exist_ok=True)
    for name, path in planned.items():
        dest = safe_path(name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists():
            with zipfile.ZipFile(path) as zf:
                dest.write_bytes(zf.read(name))
    for r in ignored:
        print(f"Skipped superseded backup: {r['path'].name}")
    for r in selected:
        print(f"Restored from: {r['path'].name}")
    print(f"RAW_RESTORE_OK {len(planned)} files -> {target}")


import sys

if len(sys.argv) > 1:
    import argparse
    parser = argparse.ArgumentParser(description="Restore Betroia raw data backups.")
    parser.add_argument("--raw-backups", required=True, help="Directory containing downloaded backup zips")
    parser.add_argument("--target", required=True, help="Destination for raw data, usually /workspace/dash-raw")
    args = parser.parse_args()

    restore_raw_backups(args.raw_backups, args.target)
    raise SystemExit(0)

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
