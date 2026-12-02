#!/usr/bin/env bash
# Encrypt + commit + push. Idempotent: if nothing changed, nothing is committed.
# Needs env: DASHBOARD_PASSWORD (never stored in the repo) and GH_TOKEN (push).
set -euo pipefail
cd "$(dirname "$0")/.."
: "${DASHBOARD_PASSWORD:?DASHBOARD_PASSWORD not set}"
: "${GH_TOKEN:?GH_TOKEN not set}"
REPO="Evan5888/betroia-dashboard"

python3 tools/add_day.py --check
python3 tools/build.py

# --- leak guard: no plaintext business data / password may be in anything that will be committed ---
git add -A
if git diff --cached --name-only | grep -Eq '^(private/|.*data\.(json|js)$)'; then echo "refusing: plaintext file staged" >&2; git reset -q; exit 1; fi
if git diff --cached -U0 -- index.html README.md tools/lock.template.html | grep -E '^\+' | grep -Fq -- "$DASHBOARD_PASSWORD"; then
  echo "refusing: password found in staged changes" >&2; git reset -q; exit 1; fi
if git diff --cached -U0 -- index.html | grep -E '^\+' | grep -Eq '"depAmt"|"bonus_by_type"|充值金额'; then
  echo "refusing: plaintext dashboard data found in index.html" >&2; git reset -q; exit 1; fi

if git diff --cached --quiet; then echo "nothing to publish"; exit 0; fi
MSG="${1:-data update $(date -u +%F)}"
git -c user.name="Evan5888" -c user.email="357366053+Evan5888@users.noreply.github.com" commit -q -m "$MSG"
git push -q "https://x-access-token:${GH_TOKEN}@github.com/${REPO}.git" main 2>&1 | sed "s/${GH_TOKEN}/***/g"
echo "published $(git rev-parse --short HEAD)"
