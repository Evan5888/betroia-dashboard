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

# --- leak guard: no plaintext business data / password / token / backend URL may be committed ---
# Stage ONLY what the published site needs (build.py writes index.html + version.json).
# Never `git add -A`: unrelated work in progress must not be committed. For a code commit, list extra
# tracked paths in PUBLISH_EXTRA (space-separated), e.g. PUBLISH_EXTRA="tools/raw_to_days.py".
PUBLISH_FILES=(index.html version.json)
read -r -a EXTRA_FILES <<< "${PUBLISH_EXTRA:-}"
git add -- "${PUBLISH_FILES[@]}" "${EXTRA_FILES[@]}"
bash tools/leak_check.sh || { git reset -q; exit 1; }

if git diff --cached --quiet; then echo "nothing to publish"; exit 0; fi
MSG="${1:-data update $(date -u +%F)}"
git -c user.name="Evan5888" -c user.email="357366053+Evan5888@users.noreply.github.com" commit -q -m "$MSG"
git push -q "https://x-access-token:${GH_TOKEN}@github.com/${REPO}.git" main 2>&1 | sed "s/${GH_TOKEN}/***/g"
echo "published $(git rev-parse --short HEAD)"
