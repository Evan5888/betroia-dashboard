#!/usr/bin/env bash
# Daily job: <raw_dir with the exported CSVs> -> validate -> upsert data -> encrypt -> push.
#   bash tools/daily_update.sh /workspace/dash-raw/2026-12-02 [--no-snapshot]
#   DRY_RUN=1 bash tools/daily_update.sh <dir>        # validate only, change nothing
#   18_bonus_recipients.json (赠送人数, 配置后台 奖励发放记录) is OPTIONAL: if missing/invalid the update still runs and 赠送人数/人均赠送 show —; see private/EXPORT_RUNBOOK.md
#   19_game_vendor_daily_MXN.csv (厂商分类) is OPTIONAL: if missing or it doesn't reconcile with 17, 厂商分类 keeps its old days and everything else updates; see private/EXPORT_RUNBOOK.md
#   ALLOW_BONUS_MISMATCH=1 (or --allow-bonus-mismatch): allow only a tiny 01 vs 14/16 lag on the latest day
# Needs env: DASHBOARD_PASSWORD, GH_TOKEN. Exits non-zero (and publishes nothing) if a CSV is missing or any check fails.
set -euo pipefail
cd "$(dirname "$0")/.."
RAW="${1:-}"; shift || true
[ -n "$RAW" ] && [ -d "$RAW" ] || { echo "usage: daily_update.sh <raw_dir> [--no-snapshot]" >&2; exit 2; }
: "${DASHBOARD_PASSWORD:?DASHBOARD_PASSWORD not set}"
: "${GH_TOKEN:?GH_TOKEN not set}"
EXTRA=("$@")
NOSNAP=0; for a in "${EXTRA[@]:-}"; do [ "$a" = "--no-snapshot" ] && NOSNAP=1; done

# 1) every required export must be present (clear message, nothing is touched)
PATTERNS=("01_platform_report_MXN.csv" "02_recharge_report_MXN.csv" "03_daily_first_deposit_MXN.csv" "04_vip_report_MXN.csv" "05_daily_market_overview_MXN.csv"
  "06_retention_dapan_register.csv" "07_retention_dapan_firstdeposit.csv" "08_retention_dapan_depositors.csv"
  "14_bonus_report_daily_MXN*.csv" "1[56]_bonus_detail_by_type_daily_MXN*.csv" "17_daily_game_category_MXN.csv")
if [ "$NOSNAP" = 0 ]; then
  PATTERNS+=("09_retention_dapan_tier1_firstdeposit.csv" "10_retention_dapan_non_tier1_firstdeposit.csv" "11_retention_dapan_login.csv" "12_retention_dapan_bet.csv" "13_bonus_report_total_by_type_MXN.csv")
fi
MISSING=()
for p in "${PATTERNS[@]}"; do compgen -G "$RAW/$p" >/dev/null || MISSING+=("$p"); done
if [ "${#MISSING[@]}" -gt 0 ]; then
  echo "ERROR: required CSV(s) missing in $RAW:" >&2; printf '  - %s\n' "${MISSING[@]}" >&2
  echo "Nothing was changed or published." >&2; exit 3
fi

# 2) validate everything first, without writing
python3 tools/raw_to_days.py "$RAW" --dry-run "${EXTRA[@]:-}" || { echo "ERROR: validation failed — nothing was changed or published." >&2; exit 4; }
[ "${DRY_RUN:-0}" = 1 ] && { echo "DRY_RUN: validation passed, stopping."; exit 0; }

# 3) back up the plaintext data, upsert (only the export window is refreshed;
#    days already stored outside the window — including history from 开盘日 2026-06-26 — are kept), publish
mkdir -p private/data/backup
cp private/data/data.json "private/data/backup/data.$(date -u +%Y%m%dT%H%M%SZ).json" 2>/dev/null || true
ls -1t private/data/backup/data.*.json 2>/dev/null | tail -n +15 | xargs -r rm -f
python3 tools/raw_to_days.py "$RAW" "${EXTRA[@]:-}" || { echo "ERROR: upsert failed — nothing published." >&2; exit 4; }
LATEST=$(python3 -c "import json;print(json.load(open('private/data/data.json'))['meta']['data_through'])")
# 3b) 道具来源拆分（Evan 2026-12-10）：D 的导出必须已经 ingest（bash private/daily_item_split.sh D），这里 build + 对账（三个分类逐日各活动之和 == 分类总额）。
#     不通过 / 没做 = 不发布（data.json 已更新但看板不动），把缺口告诉 Evan。ITEM_SPLIT=skip 只在 Evan 明确同意时使用。
if [ "${ITEM_SPLIT:-on}" != "skip" ] && [ -f private/daily_item_split.sh ]; then
  bash private/daily_item_split.sh --build "$LATEST" || { echo "ERROR: 道具来源拆分未通过/未完成 — 看板没有发布。见 private/EXPORT_RUNBOOK.md 6.3。" >&2; exit 5; }
fi
bash tools/publish.sh "data $LATEST"
# 4) 赠送人数 (18) must cover every window ending at the latest day; if not, 7日/14日/30日 show 「—」 -> say so loudly (backfill: see private/EXPORT_RUNBOOK.md §6)
python3 tools/recipients.py check || echo "NEEDS_BACKFILL_18: 赠送人数 windows missing for $LATEST — run the 配置后台 query + 'python3 tools/recipients.py merge' + 'bash tools/publish.sh \"data $LATEST 赠送人数\"'"
