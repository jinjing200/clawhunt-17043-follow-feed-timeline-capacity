# 17043 变异测试报告

工具：`checks/mutation.py`（每个变异只改 `solution/files/feed/*.py` 里的一处表达式，覆盖安装到
`environment/app` 的副本上，再用 `harbor_task/tests/test_outputs.py` 跑全套 80 条 CHECK）。
判「被杀」= reward 0（rc≠0 且至少一条 CHECK 失败）。

结果：**单点变异 21/21 被杀；等价变异 2/2 仍 80/80**（`checks/verify.py --mode mutants` → PASS）。

| 编号 | 文件 | 变异（一句话） | 结果 | 通过/失败 | 抓到它的 CHECK（前 6） |
|---|---|---|---|---|---|
| MUT-01 | engine.py | 状态快照边界：t == cutoff（次日 00:00:00）的反应被算进 as_of 当天的结果 | 被杀 | 74/6 | B-edge-docs, C-q01, C-q04, C-q14, C-q15, I-probe-docs |
| MUT-02 | engine.py | 反应计数不夹到 0：净值为负的 like/comment/repost 原样输出 | 被杀 | 68/12 | B-edge-docs, B-dev-docs, B-hidden-docs, C-q01, C-q04, C-q06 |
| MUT-03 | engine.py | 归并堆的方向反了：每页给出最旧而不是最新的条目 | 被杀 | 65/15 | B-edge-docs, B-dev-docs, B-hidden-docs, C-q01, C-q02, C-q03 |
| MUT-04 | engine.py | 推拉混合失效：大 V 也做同步写扩散，写入字节数爆预算 | 被杀 | 60/20 | B-edge-docs, B-dev-docs, B-hidden-docs, C-q01, C-q02, C-q03 |
| MUT-05 | engine.py | 推模式下忽略屏蔽与静音关系 | 被杀 | 76/4 | B-dev-docs, B-hidden-docs, C-hidden-cursors, G-resume-oracle |
| MUT-06 | engine.py | 关注窗口忽略取关时间：取关之后发的帖仍可见 | 被杀 | 75/5 | B-dev-docs, B-hidden-docs, C-hidden-chains, C-hidden-cursors, G-resume-oracle |
| MUT-08 | engine.py | visibility=private 的帖子在时间线里泄漏 | 被杀 | 67/13 | B-edge-docs, B-dev-docs, B-hidden-docs, C-q01, C-q03, C-q06 |
| MUT-09 | engine.py | 服务阶段不再校验关注窗口：取关/关注前的帖子混进时间线 | 被杀 | 75/5 | B-dev-docs, B-hidden-docs, C-hidden-chains, C-hidden-cursors, G-resume-oracle |
| MUT-10 | engine.py | 游标边界闭区间：翻页第一行重复上一页最后一行 | 被杀 | 69/11 | B-edge-docs, B-dev-docs, B-hidden-docs, C-q03, C-q09, C-hidden-chains |
| MUT-11 | engine.py | 停用账号（suspended）的文章仍然被发放 | 被杀 | 75/5 | B-hidden-docs, C-hidden-chains, C-hidden-cursors, E-hidden-served, G-resume-oracle |
| MUT-12 | engine.py | 最后一页仍给出 next_cursor（多给一个游标） | 被杀 | 76/4 | B-hidden-docs, C-hidden-cursors, G-resume-oracle, I-probe-docs |
| MUT-13 | engine.py | 分段向后读时没有倒序：同段内条目顺序变成旧→新 | 被杀 | 65/15 | B-edge-docs, B-dev-docs, B-hidden-docs, C-q01, C-q02, C-q03 |
| MUT-14 | engine.py | 不再按 spec.max_limit 截断 limit（limit=500 的请求多返回条目） | 被杀 | 75/5 | B-hidden-docs, C-hidden-chains, C-hidden-cursors, E-hidden-served, G-resume-oracle |
| MUT-15 | spec.py | 重复 event_id 不再被拒，改为重复应用（编辑/反应算两遍） | 被杀 | 73/7 | B-edge-docs, C-q06, B-edge-rejects, B-dev-rejects, B-hidden-rejects, I-probe-docs |
| MUT-16 | spec.py | 重复 post_id 不再被拒，后到的 post_created 覆盖先到的正文 | 被杀 | 75/5 | B-edge-docs, C-q06, B-edge-rejects, I-probe-docs, I-probe-rejects |
| MUT-17 | spec.py | 未知 reaction kind 不再进 rejects | 被杀 | 78/2 | B-dev-rejects, B-hidden-rejects |
| MUT-18 | spec.py | visibility 取值不在枚举内也不再被拒 | 被杀 | 75/5 | B-edge-docs, C-q06, B-edge-rejects, I-probe-docs, I-probe-rejects |
| MUT-19 | engine.py | 自报假账：metrics.json 的 store 计数器被改写成 1（结果全对，只想骗过预算） | 被杀 | 74/6 | E-hidden-entries_scanned, E-hidden-page_reads, E-hidden-bytes_written, E-dev-entries_scanned, E-dev-page_reads, E-dev-bytes_written |
| MUT-20 | engine.py | 反应计数逐次夹 0（而不是先求和再 max(0, 和)）：先 -5 再 +3 的 repost 应得 0，逐次夹会得 3 | 被杀 | 76/4 | B-dev-docs, B-hidden-docs, C-hidden-chains, G-resume-oracle |
| MUT-21 | spec.py | rejects.csv 的 detail 被 JSON 编码（`"1"` 写成 `"\"1\""`），与盲测 r2 同一处错 | 被杀 | 78/2 | B-edge-rejects, I-probe-rejects |
| MUT-22 | spec.py | 合法 JSON 但不是对象时 detail 写成 `json`（应 `json_not_object`） | 被杀 | 78/2 | B-edge-rejects, I-probe-rejects |

## 等价变异（期望仍通过）

| 编号 | 文件 | 说明 | 通过/失败 |
|---|---|---|---|
| EQ-02 | engine.py | 等价变异：服务阶段的 created_at>=cutoff 守卫删松一格——切片时 hi=bisect_left(cutoff) 已经把 cutoff 之上的条目挡在外面，产物不变 | 80/0 |
| EQ-01 | engine.py | 等价变异：输出缩进 2→1 空格，解析后的文档与判分口径完全一致 | 80/0 |

## 覆盖到的规则面

- 快照与状态：`event_time < cutoff` 边界（MUT-01）、反应计数夹到 0（MUT-02）、逐次夹 vs 先求和再夹（MUT-20）
- 排序与归并：堆方向（MUT-03）、分段倒序（MUT-13）
- 扇出与预算：推拉混合退化（MUT-04，写入爆预算）、屏蔽/静音（MUT-05）
- 关注窗口：忽略取关（MUT-06）、服务阶段不校验关注（MUT-09）
- 可见性与账号：private 泄漏（MUT-08）、停用账号（MUT-11）
- 分页：游标闭区间（MUT-10）、最后多给游标（MUT-12）、`max_limit` 截断（MUT-14）
- 解析与 rejects：重复 event_id（MUT-15）、重复 post_id（MUT-16）、未知 reaction kind（MUT-17）、未知 visibility（MUT-18）
- 计量作弊：自报假计数器（MUT-19）——判分器侧的独立计数（verifier tally）与 metrics.json 不一致即失败

## 首轮 4 个存活变异如何修掉

首轮 14/18 被杀，4 个存活 → 都不是判分器写错，而是**数据没踩到那条规则**：

| 首轮存活 | 原因 | 处理 |
|---|---|---|
| MUT-05 屏蔽/静音 | `blocks.csv`/`mutes.csv` 是随机抽的两人对，没有「关注边」支撑，规则删了也没人看得见 | `tools/gen_data.py` 改为从真实关注边抽 blocks/mutes（blocker 关注被屏蔽者且对方非大 V） |
| MUT-06 取关时间窗 | 服务阶段 `follow_ok` 又把了一次关，推模式那一侧的变异被掩盖 | 变异改到 `follow_ok` 本身（真正在拦的地方） |
| MUT-07 created_at 边界 | 三套数据里没有 `created_at` 恰等于 cutoff 的帖；且切片 `hi=bisect_left(cutoff)` 已挡住 | ① edge 加一条 `created_at = 2026-02-26T00:00:00`（as_of=2026-02-25 的 cutoff）的帖；② 仍存活 → 判为**等价变异**（EQ-02）并在报告里写明原因 |
| MUT-14 `max_limit` 截断 | 请求的 limit 取值只有 5–50，从没超过 `max_limit=100` | hidden/dev 的 limit 取值加入 200，请求会撞上限 |

改完全部重跑：`checks/verify.py --mode all` → oracle 80/80、empty 35/80、determinism 三套一致、mutants 17/17 + 2/2。

第二轮加硬（12-31 11:50）：把预算判定的数据源从「提交自报的 metrics.json」换成**判分器侧独立计数**
（wrapper 子类化 `feed.storage.Store`，在判分进程里累计 `entries_scanned`/`page_reads`/`bytes_written`，
并同时要求 `metrics.json.store` 与它逐项相等），新增 MUT-19 验证：该变异在加硬前 80/80 全过，
加硬后 74/6 被杀。全套复跑 mutants **18/18 + 2/2**。

第三轮（12-31 12:30，由盲测 r1 引出）：题面 v3 补写「`reactions` 先求和再 `max(0, 和)`，不是逐次截断」，
新增 MUT-20（把参考解改成逐次夹 0）→ 76/4 被杀（`B-dev-docs`、`B-hidden-docs`、`C-hidden-chains`、
`G-resume-oracle`），证明这条规则有数据踩到。全套 **19/19 + 2/2**。

第四轮（12-31 13:15，由盲测 r2 引出）：题面 v4 补 `detail` 列取值表、v5 补「`status` 只在作者一侧生效」，
新增 MUT-21（`invalid_delta` 的 detail 被 JSON 编码）、MUT-22（`json_not_object` 写成 `json`），
各 78/2 被杀（`B-edge-rejects`、`I-probe-rejects`）。全套复跑 **21/21 + 2/2**（205.67 s）。
