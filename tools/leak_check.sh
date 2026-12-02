#!/usr/bin/env bash
# Fails (exit 1) if anything staged looks like plaintext dashboard data, the password, a token or a backend URL.
# Run after `git add`, before `git commit`. Needs DASHBOARD_PASSWORD (only to look for it; never printed).
set -u   # (no pipefail on purpose: `grep -q` closes the pipe early)
cd "$(dirname "$0")/.."
fail() { echo "leak check FAILED: $1" >&2; exit 1; }
git diff --cached --name-only | grep -Eq '^(private/|.*data\.(json|js)$|.*\.csv$|.*EXPORT_RUNBOOK)' && fail "plaintext/private file staged"
if [ -n "${DASHBOARD_PASSWORD:-}" ]; then
  git diff --cached -U0 -- index.html README.md tools/lock.template.html | grep -E '^\+' | grep -Fq -- "$DASHBOARD_PASSWORD" && fail "password found in staged changes"
fi
git diff --cached -U0 -- index.html | grep -E '^\+' | grep -Eq '"depAmt"|"bonus_by_type"|充值金额' && fail "plaintext dashboard data in index.html"
git diff --cached -U0 -- . ':!tools/leak_check.sh' | grep -E '^\+' | grep -Eiq 'github_pat_|ghp_[A-Za-z0-9]{20}|x-access-token:[^$"{ ]|https?://boss[^ ]*(betroia|baidu)' && fail "token or backend URL in staged changes"
exit 0
