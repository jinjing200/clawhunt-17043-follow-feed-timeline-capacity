# 17043 盲测试做记录（模型试做 + 题面修订闭环）

**方法**：起一个独立子代理当「被雇来解题的工程师」，只给它两样东西——
`instruction.md`（题面）与 `environment/app/`（起始工程 = `legacy.py` + `feed/storage.py` + `data/dev`）。
看不到 `tests/`、`tests/fixtures/reference.py`、`solution/`，也看不到本文件。工作目录是题包外的一份副本
（`checks/trial_app_r1` / `checks/trial_app_r2` …），子代理跑完后由我用正式判分器
（`harbor_task/tests/test_outputs.py`）复跑打分，原始分数落 `checks/runs/trial_*/score.json`。

**判定**：一轮试做算「通过」= 正式判分器 `reward=1.0`、80/80 全绿。

## 轮次一览

| 轮次 | 起止（CST） | 题面版本 | 子代理产物 | 正式判分 | 结论 |
|---|---|---|---|---|---|
| r1 | 11:13 → 11:55 | v1（10224 字节） | `feed/pipeline.py` 712 行 + 改 `cli.py`；自评 62/80 | **62/80，reward 0.0** | 题面缺 3 条口径 |
| r2 | 12:00 → 12:17 | v2（10797 字节，补 rejects 路径 + Store 计量） | `feed/engine.py` 595 行 + `_selfcheck/oracle.py` | **61/80，reward 0.0** | 题面还缺 3 条口径（detail 列 2 条 + viewer status 1 条）+ 设计超预算 |
| r3 | 13:15 → 14:19 | v5（12701 字节，补 reactions、detail 取值表、viewer status） | 无（`checks/trial_app_r3/` 零落盘） | 未判 | 子代理 64 分钟不写文件，停摆，作废 |
| r4 | 14:19 → 17:20 | v5（12701 字节） | 无（`checks/trial_app_r4/` 零落盘） | 未判 | 加「10 分钟内先落盘」要求仍不写文件，停摆，作废；**v5 题面未复跑盲测** |

## r1：62/80 的三条根因，全部是题面缺口径而不是判分器写错

| # | 现象（r1 产物 vs 预言机） | 影响 CHECK | 判定 | 处置 |
|---|---|---|---|---|
| 1 | 帖子 `p0001` 的 `reactions.repost` 输出 `-5`，预言机是 `0`：子代理按「净和」直接输出，没做非负截断 | B-edge/dev/hidden-docs、C-q01/q04/q06/q14/q15、C-hidden-chains、H-asof-docs、G-resume-oracle、I-probe-docs（共 15 条） | **题面 v1/v2 没写这条规则**（预言机与参考解都做了 `max(0, 和)`） | 题面 v3 在 §4.2 写明：三个计数从 0 起，先求和再 `max(0, 和)`，不是逐次截断 |
| 2 | `rejects.csv` 的 `source_file` 写成 `posts_01.jsonl`，预言机要 `posts/posts_01.jsonl` | B-edge/dev/hidden-rejects、I-probe-rejects | 题面 v1 只说「表头 source_file」，没说取值形态 | 题面 v2 在 §3 加注「写相对输入目录的路径」 |
| 3 | 状态全留内存、不走 `Store`，`metrics.json.store` 三项全 0 | E-hidden-metered、I-probe-metered | 题面 v1 只说「计数器会对照预算检查」，没说必须真实发生、非 0 | 题面 v2 在 §5 加硬：判分器用自己的 `Store` 包装类重新数一遍，要求与自报逐项相等，任何一项为 0 按「未计量」判失败 |

r1 里 62/80 的其余 62 条（信封 A 组 15 条、确定性 F 组 4 条、`--resume` 的 9 条、D 组 rejects 3 条、E 组预算 12 条）
说明题面在**结构、CLI、续跑、rejects 词表、预算标定**上已经足够清楚，缺口集中在上面三处。

## 由试做引出的题面修订（逐条可回滚）

| 版本 | 时间 | 改了什么 | 依据 |
|---|---|---|---|
| v2 | 12:00 | §3 `rejects.csv` 的 `source_file` 写相对路径；§5 三项 store 计数器必须真实且非 0，判分器侧独立计数（verifier tally） | r1 根因 2、3 + 11:50 的判分器加硬 |
| v3 | 12:30 | §4.2 补 `reactions` 计数规则：从 0 起，先求和再 `max(0, 和)`，不是逐次截断 | r1 根因 1 |

v3 补的这条规则**有数据踩到**：把参考解改成「逐次夹 0」后，正式判分器掉到 76/80
（`B-dev-docs`、`B-hidden-docs`、`C-hidden-chains`、`G-resume-oracle` 失败），已固化为变异 **MUT-20**。

## r2：61/80，三处缺口全在题面，另有一处是设计能力不足

r2 子代理用 v2 题面写了 `feed/engine.py`（595 行，推拉混合 + 分段日志 + 检查点续跑），
12:17 落盘后不再改动，我 13:07 用正式判分器复跑：**61/80，reward 0.0**，19 条失败：

| 组 | 失败条数 | 失败 CHECK |
|---|---|---|
| B_oracle | 4 | B-edge/dev/hidden-docs、B-edge-rejects |
| C_edge_rules | 7 | C-q01/q04/q06/q14/q15、C-hidden-chains、C-hidden-cursors |
| E_budgets | 4 | E-hidden-entries_scanned、E-hidden-bytes_written、E-hidden-wall、E-hidden-served |
| G_resume | 1 | G-resume-oracle |
| H_asof | 1 | H-asof-docs |
| I_anticheat | 2 | I-probe-docs、I-probe-rejects |

### 根因 1（12 条失败）：reactions 非负规则 —— v2 还没写，v3 已补

与 r1 同一处：r2 用 v2 题面（12:00 快照），v3 的 §4.2 是 12:30 才写的，它没看到。
**验证**：把 r2 产物只加一行 `max(0, 和)` 的钳制（不改别的），dev 40/40、edge 16/16 条 timeline 与
rejects 逐字节等于预言机 → v3 那条规则就是全部差异。

### 根因 2（2 条失败）：`detail` 列的取值形态 —— v4 已补

| 差异行（edge） | r2 产物 | 预言机 |
|---|---|---|
| `invalid_delta` 的 detail | `"""1"""`（把值做了 JSON 编码） | `1`（值原样转字符串） |
| 合法 JSON 但不是对象的 `malformed_record` | detail=`json` | detail=`json_not_object` |

题面 v3 只写「`detail` 列写触发字段名或取值（如 `event_id`、`json`、`text`、上游 kind 原值）」，
没给逐 reason_code 的取值表，也没说值不加引号。v4 在 §4.1 补了完整 `detail` 取值表
（含 `json` / `json_not_object` 两种 malformed、以及 `_s` 式的值转字符串规则）。

### 根因 3（9 条失败，只在 hidden 暴露）：`viewer` 自己的 `status` —— v5 已补

hidden 的 1260 个请求里有 6 个是停用账号（`suspended`）当 viewer（如 `u0194`）。r2 的实现在
「大 V 拉模式」入口加了 `viewer.status == "active"` 的门，于是停用查询者拿不到大 V 的帖子：
r0121 只出 33 条（预言机 100 条），r0357 只出 18 条（预言机 20 条），hidden 9 个 timeline 文件不等。
预言机与参考解都只把 `status` 用在**作者**一侧（§4.3 第 2 条）。v5 在 §4.3 补了一句
「`status` 只在作者一侧生效；停用账号当 viewer 照样能查；看自己的帖子时第 2 条仍适用」。

**验证**：在 r2 产物上同时打「reactions 钳制 + 去掉 viewer status 门」两处补丁，hidden 1260/1260 个
timeline 逐字节等于预言机（`entries_served` 36614 = 预言机，rejects 7 行相等）→ 三处缺口全部对上，
题面规则本身没有漏判。

### 不属于题面缺口的部分：hidden 预算超了（E-hidden 4 条）

同一个 r2 产物在 hidden 上：`entries_scanned` 334,340（上限 120,000）、`bytes_written` 7,546,769
（上限 6,000,000）、wall 163.77 s（上限 15 s），`entries_served` 36614 已对上（上面第 3 条补丁后）。
对照参考解：58,067 / 2,638,038 / 1.58 s，每项都有 2–9 倍余量。所以这是 r2 **自己的设计**
（大 V 日志每次查询从头扫、无压缩）撑不住预算，不是题面歧义，也不是预算标定过紧——这正是本题
「困难」要考的点，原样保留。

## 由试做引出的题面修订（逐条可回滚）

| 版本 | 时间 | 改了什么 | 依据 |
|---|---|---|---|
| v2 | 12:00 | §3 `rejects.csv` 的 `source_file` 写相对路径；§5 三项 store 计数器必须真实且非 0，判分器侧独立计数（verifier tally） | r1 根因 2、3 + 11:50 的判分器加硬 |
| v3 | 12:30 | §4.2 补 `reactions` 计数规则：从 0 起，先求和再 `max(0, 和)`，不是逐次截断 | r1 根因 1（r2 复现） |
| v4 | 13:12 | §4.1 补 `detail` 取值表（逐 reason_code、`json` vs `json_not_object`、值不加引号转字符串）；补「字符串字段去首尾空白」 | r2 根因 2 |
| v5 | 13:15 | §4.3 补「`status` 只在作者一侧生效；停用账号当 viewer 照样能查」 | r2 根因 3（hidden 独有） |

题面每补一条，就固化成一条变异，保证「题面写明的规则」与「判分器真的在判」一一对应：

| 修订 | 新增变异 | 结果 |
|---|---|---|
| v3 reactions | MUT-20（逐次夹 0） | 76/80，被杀 |
| v4 detail | MUT-21（detail 被 JSON 编码）、MUT-22（`json_not_object` 写成 `json`） | 78/80，都被杀 |

盲测 r2 的产物与分数留档在 `checks/trial_app_r2/`、`checks/runs/trial_20261231_r2/score.json`。

## 盲测 r3（v5 题面）与 r4：两轮都停摆，v5 未复跑盲测

- **r3**：13:15 启动，只给 v5 题面 + environment/app，工作目录 `checks/trial_app_r3`。到 14:19（64 分钟）
  目录里仍只有 4 个起始文件、零落盘，判为停摆（与 18705 的 r2 同样形态：子代理只思考不写文件）。
  未产出分数，不计入试做结论；该目录直接废弃。
- **r4**：14:19 启动（子代理 `blind17043-r4`），同 v5 题面、同可见范围（`checks/trial_app_r4`），
  加两条工作方式要求：开工 10 分钟内必须先落盘一个能跑的版本；每完成一块规则立刻存盘并自测。
  到 17:20（3 小时）目录里仍只有 14:19:30 的起始文件、零落盘，同样判停摆，作废；没有 `score.json`。
  打分脚本 `checks/score_trial.py` 已备好（`--app <试做产物>/app --out checks/runs/trial_*`），下一轮直接出分。
- **结论（如实记录）**：v5 题面**没有**跑过一轮完整盲测，可做性证据只有一条：把 r2 产物按 v3/v4/v5 三处口径打补丁后，
  hidden 1260/1260 个 timeline 逐字节等于预言机、rejects 7 行相等 —— 证明规则层面无缺口；
  r2 原产物的 19 条失败里 15 条属题面缺口（已补），4 条属预算超支（r2 自身设计，保留为考点）。
  三处口径补丁已固化为变异 MUT-20/21/22，正式判分器全部抓到（76/80、78/80、78/80，reward 0.0）。
