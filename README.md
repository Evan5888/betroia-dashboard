# Betroia运营看板

访问需要密码。仓库里**只有密文**：`index.html` = 解锁页面 + AES-256-GCM 密文（PBKDF2-SHA256 · 1,000,000 次 · 随机盐 / 每次随机 IV）。
页面、样式、脚本、全部数据都在密文里，浏览器用 WebCrypto 本地解密，密码不会上传。明文数据只保存在本机被 git 忽略的 `private/` 目录。

```
index.html            公开：解锁页 + 密文（每次发布重新生成）
assets/               echarts.min.js（开源库）、logo.png
tools/build.py        加密生成 index.html（需要环境变量 DASHBOARD_PASSWORD）
tools/add_day.py      把某天的基础字段写入 private/data/data.json（校验后才落盘）
tools/publish.sh      一键：校验 → 加密 → 泄露检查 → commit → push（幂等）
tools/restore.py      盒子重置后，用密码从 index.html 还原 private/
tools/raw_to_days.py  后台导出的 17 份 CSV → 校验 → upsert 进 data.json（含留存/复充/LTV 回填、区间快照、新彩金类型）
tools/daily_update.sh 每日一键：检查文件齐全 → 校验 → 备份 → 更新数据 → publish.sh（提交信息 `data <最新日期>`）
tools/window.py       打印/写入当天的导出窗口 manifest.json（墨西哥时间最近 31 天，到昨天）
tools/compare_data.py 比较两份 data.json（null 与缺省视为相同）
tools/leak_check.sh   提交前泄露检查（明文数据 / 密码 / token / 后台地址 / 私有文件）
private/ (gitignored) data/data.json（明文数据）、app/（页面源码）、salt.b64
```

## 每日自动更新（从后台 CSV）
本机私有手册 `private/EXPORT_RUNBOOK.md` 说明如何在后台导出 17 份 CSV（窗口 = 墨西哥时间最近 31 天到昨天，每天刷新窗口内全部日期，所以留存/复充/LTV 会自动回填）。
```bash
python3 tools/window.py --out /workspace/dash-raw/<昨天>        # 写 manifest.json
# ……导出并放入该目录……
bash tools/daily_update.sh /workspace/dash-raw/<昨天> [--no-snapshot]   # DRY_RUN=1 只校验
```
任何 CSV 缺失、日期不全、币种/日期范围对不上（01/02/14/彩金明细逐日对账、13 与明细对账）都会非 0 退出，不改数据、不发布。默认严格对账；仅当需要忽略「最后一天平台报表(01) 总赠送金额相对 14/16 的微小同步延迟」时，才加 `--allow-bonus-mismatch` 或环境变量 `ALLOW_BONUS_MISMATCH=1`（14 与 16 仍必须一致，更早日期或超过 50 MXN / 0.01% 的差额仍会失败）。
需要 pandas。`meta.data_through` = 最新日期，页面显示“数据更新至”该日期（`meta.updated_at` 是写入时间）。

## 每日更新流程（手工 JSON/CSV）
```bash
export DASHBOARD_PASSWORD=...   # 不要写进任何文件
export GH_TOKEN=...             # 推送用
python3 tools/add_day.py day.json      # 或 day.csv
bash tools/publish.sh "data 2026-12-02"
```
`publish.sh` 在数据没变时不提交；提交前会检查暂存区里没有明文数据/密码。
当天数据写入后，之前日期的**留存 / 复充 / LTV 回填**也走同一个入口（只给要补的键，值为 null 的键不会覆盖已有数据）。

## 数据结构 `private/data/data.json`
顶层：`meta`（title/currency/timezone/updated_at/data_through）、`game_cats`（游戏分类顺序）、`bonus_types`（彩金类型目录 `{name,cat,id,display,source,cfg_order}`；`name` 为账变名，`display` 为配置后台活动名）、`bonus_cat_order`、
`snapshot`（区间级数据，见下）、`days`（**每天一行**，按日期升序）。

`days[]` 每行字段（日期按墨西哥时间，金额 MXN）：

| 键 | 含义 | 必填 | 推测来源（按字段名推断，未对照后台核实） |
|---|---|---|---|
| date | YYYY-MM-DD | ✔ | |
| reg | 注册人数 | ✔ | 运营日报 |
| act | 活跃人数 | ✔ | 运营日报 |
| dep | 充值人数 | ✔ | 运营日报 |
| fd | 首充人数 | ✔ | 运营日报 |
| depAmt | 充值金额 | ✔ | 运营日报 |
| wd / wdN | 提现金额 / 提现人数 | ✔ | 运营日报 |
| bet / betN | 投注金额 / 投注人数 | ✔ | 运营日报 |
| ggr | 公司输赢（GGR） | ✔ | 运营日报 |
| bonus | 总赠送金额 | ✔ | 运营日报 / 赠送汇总 |
| fdAmt | 首充金额 | ✔ | 首充报表 |
| fdBonus | 首充赠送金额 | ✔ | 首充报表 |
| fdBet | 首充用户投注金额 | ✔ | 首充报表 |
| fdGGRr | 首充用户盈亏率（%，后台给出的 2 位小数值） | ✔ | 首充报表 |
| oldN | 老用户充值人数 | ✔ | 老用户报表 |
| oldAct | 老用户活跃人数 | ✔ | 老用户报表 |
| oldGGRr | 老用户盈亏率（%，后台给出，截断 2 位） | ✔ | 老用户报表 |
| comm | 数据后台口径的佣金赠送（含幸运翻卡；页面不再用它，佣金赠送改按 bucket 汇总） | ✔ | 代理报表 |
| fdCost | 首充成本 | ✔ | 渠道/首充成本报表 |
| fdRe | 首充 1–7 日复充率（%）数组 `[d1..d7]`，未成熟为 null | 回填 | 首充复充报表 |
| ret.register | `{n,l2,d2,l3,d3,l7,d7,l30,d30}` 注册会员队列：n=队列人数，lX/dX=第X日登录/充值留存人数 | 回填 | 留存报表 |
| ret.firstdeposit | `{l2..d30}` 首充会员队列（队列人数 = fd，次日充值留存 d2 同时用作"首充次日复充"分子） | 回填 | 留存报表 |
| ret.depositors | `{l2..d30}` 充值会员队列（队列人数 = dep） | 回填 | 留存报表 |
| ltv7 / ltv14 / ltv30 | 首充 LTV，未成熟为 null | 回填 | 首充成本报表 |
| okRate | 支付成功率（%，目前页面不展示，保留） | 可选 | 支付报表 |
| game.<分类>.{bet,ggr} | 6 个游戏分类每日投注/输赢（分类名必须与 `game_cats` 一致） | ✔ | 游戏报表 |
| vip.<1..12>.{act,bet,dep} | VIP1–12 每日活跃人数/投注/充值 | ✔ | VIP报表 |
| bonus_by_type.<彩金类型>.{amt,n} | 各彩金类型当日赠送金额 / 人次（当天没发放可省略，视为 0） | ✔ | 活动赠送报表 |

出现新的彩金类型时，在该行加 `"new_bonus_types": {"类型名": "分类"}`（分类取 `bonus_cat_order` 里的值，如 `首充/新人`、`亏损返现`…）。
CSV 输入用点号列名：`depAmt`、`ret.register.l2`、`fdRe.1`…`fdRe.7`、`game.老虎机-Slots Games.bet`、`vip.3.dep`、`bonus_by_type.竞标赛奖励.amt`。

### 区间级数据 `snapshot`（不是按天的）
`{from,to,uniq_total,uniq:{彩金类型:去重人数},cohort_rows:[{name,vals[8],computed}]}`，其中 uniq 对应「各活动汇总」里每个活动的去重人数 / 人均赠送（只在所选区间 = snapshot 区间时显示），cohort_rows 对应「分群留存对比」表；uniq_total 不再展示（它只是各活动人数相加，没有跨活动去重）。
其中注册/首充/充值会员 3 行由页面按每日队列数据**加权计算**（`computed:true`），一级首充 / 非一级首充 / 登录会员 / 投注会员 4 行是后台直接给出的区间值。
需要刷新时：`python3 tools/add_day.py --snapshot snap.json`。

## 指标公式（均在页面里由基础字段计算，区间合计 = 先求和再相除）
- 充提差 = depAmt − wd；充提差比 = 充提差 / depAmt
- 投充比 = bet / depAmt；盈亏率 = ggr / bet；NGR = ggr − bonus
- 赠送充值比 = bonus / depAmt；赠送占GGR比 = bonus / ggr
- 注转充 = fd / reg；付费率 = dep / act；ARPPU = depAmt / dep
- 首充ARPPU = fdAmt / fd；首充赠送充值比 = fdBonus / depAmt
- 老用户充值金额 = depAmt − fdAmt；老用户ARPPU = (depAmt − fdAmt) / oldN；老用户赠送充值比 = (bonus − fdBonus) / (depAmt − fdAmt)
- 首充盈亏率：单日 = fdGGRr；合计 = Σ(fdGGRr/100 × fdBet) / Σ fdBet。老用户盈亏率：合计 = Σ(ggr − fdGGRr/100×fdBet) / Σ(bet − fdBet)
- 首充当日/3日/7日复充率 = fdRe[0] / fdRe[2] / fdRe[6]（合计按 fd 加权）；首充次日复充率 = ret.firstdeposit.d2 / fd。首充次日/3日/7日留存·充值与复充率是同一指标（差异 ≤0.01%，仅四舍五入），已从明细和核心指标中去掉，ret.firstdeposit.d* 仍保留（次日复充率与分群留存对比要用）
- 留存 = 对应队列的 lX 或 dX / 队列人数（合计只统计已成熟的天）
- 游戏分类盈亏率 = game.ggr / game.bet；VIP / 分类占比 = 部分 / 区间合计
- 赠送人次 = Σ bonus_by_type.n；分类赠送 = 该分类下各类型 amt 之和；次均赠送 = bonus / 赠送人次；赠送构成四类（充值类活动赠送 / 非充值类活动赠送 / 道具奖励 / 佣金赠送）按 bonus_types[].bucket 汇总，非充值类 = 总赠送 − 其余三类（新类型默认归非充值类）；赠送人数 = bonus_users 中与所选区间完全一致的窗口值（跨活动去重，其他区间显示「—」），人均赠送 = bonus / 赠送人数
- 周期对比：上一等长周期（不足时用后半段对前半段）。金额类显示涨跌 %，**比率类显示两个比率直接相减的差，单位 %**（不写 pp）。

## 与原面板的差异
- 周汇总只显示与所选区间有重叠的周（原版始终显示 5 周）；"30日"= 最近 30 天（数据超过 30 天后与"全部"不同，可用自定义）。
- 新增：顶部品牌栏与"数据更新至"、分组 KPI、分段导航、移动端布局、🔒 锁定按钮。其余数字与图表数据与原面板逐项一致。


## 赠送人数（bonus_users）
`bonus_users: {"YYYY-MM-DD..YYYY-MM-DD": 人数}`，来自配置后台「奖励发放记录」（只读，按本看板的彩金类型 ID 过滤、跨活动去重）。每天日更（18_bonus_recipients.json 可选，缺失或校验失败只告警，不阻断更新，当天赠送人数显示「—」）写入最新一天、前一天、最近 14 天、再前 14 天、最近 30 天和再前 30 天六个窗口；单日值累积保留，多日窗口保留最近 45 天内结束的。页面只在所选区间与某个窗口完全一致时显示，否则「—」。bonus_types[].bucket 由 tools/activity_names.py 的 BUCKET_BY_ID 写入。


## 新充用户（ndN / ndAmt / nd1Amt / nd1N）
后台口径：新充 = 当日注册且当日首充（首充的子集）；新充付费率 = 新充人数 ÷ 注册人数（与平台报表一致）。ndN 新充人数、ndAmt 新充金额、nd1Amt 一级新充金额取自 01 平台报表，nd1N 一级新充人数取自 05 大盘日报；一级新充人数占比 = 一级新充人数 ÷ 新充人数。列缺失只告警，当天显示「—」。历史回填：`python3 tools/backfill_newdep.py <raw_dir> ...`（06-26 起有 01 历史；一级新充人数只有 05 覆盖的 11-01 起）。
