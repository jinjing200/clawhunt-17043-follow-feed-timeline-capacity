# 17043 · B4 性能与容量工程 · 社交内容 · 困难（$101）

- 平台单：problem 17043「[客户代发] B4 性能与容量工程·社交内容·困难·#08030（平台托管 $101）」
- 派单：jev_trial 自动派单，`assignment_source=jev_trial`、`bid_count=0`、`escrow_status=funded`
- 窗口：`assignment_deadline=2027-01-03T01:11:07Z` = **2027-01-03 09:11 CST**，`hand_in_window_hours=72`，`deadline=null`
- 交付渠道：`delivery_channel=platform_only`（交付正文 POST /solution，仓库 public）
- 归属：接单参谋（我）起稿并负责题包本体；平台写操作（POST /solution）只由首领执行

## 1. 客户 6 条 AC（原文）

1. 一个 Harbor 任务环境「社交内容·性能与容量工程」：任务说明、环境、参考解、判分测试齐全，环境可稳定复现。
2. 参考解通过判分，空提交不通过。
3. 测试经变异测试验证并附结果。
4. 附里程碑拆解、依赖图、各里程碑检查点。
5. 交付前完成一次模型试做与反作弊审计并附记录。
6. 附来源与授权说明。

## 2. 选题一句话

**社交内容平台「关注流时间线」的扇出与容量工程**：把起始工程里「发帖即同步全量扇出写进每个粉丝的收件箱 + 查询全表扫描」的 legacy 服务，重构成推拉混合（大 V 拉、小号推）+ 分段日志存储 + 增量压缩 + 有界内存与背压 + 可续跑的确定性时间线服务，并在给定的读放大 / 写放大 / 峰值内存 / 页读取预算内跑完全量 workload。

难度来自工程内部相互依赖，不靠拉长：扇出策略决定存储布局，存储布局决定压缩与续跑检查点，检查点决定崩溃恢复的幂等边界，预算又反过来限制每一层的实现选择。

## 3. 环境与契约（待落地到 instruction.md）

- 运行时：`python:3.11-slim`，纯标准库，无联网、不装包；`/app` 下放起始工程与可见数据。
- CLI（保持 legacy 契约不变）：
  `python3 -m feed.cli run --input <dir> --out <dir> [--profile dev|edge|hidden] [--resume]`
- 输入目录：
  ```
  <dir>/
    spec/policy.json          大V 阈值、页大小、保留窗口、可见性规则、脱敏规则
    spec/budgets.json         读放大 / 写放大 / 峰值内存 / 页读取 上限
    data/accounts.csv         账号与等级（合成）
    data/follows.csv          关注关系（合成，含大 V 扇出热点）
    data/posts_seed.jsonl     历史帖（合成）
    workload/ops.jsonl        操作流：post / edit / delete / follow / unfollow /
                              query_timeline / query_post / crash / resume
  ```
- 输出目录：`out/query_results.jsonl`、`out/rejects.csv`、`out/metrics.json`、`out/manifest.json`（逐文件 sha256）
- 成本计量：环境自带 `feed/storage.py`（有界页缓存 + 计数器，被测试读取）：`page_reads`、`entries_scanned`、`bytes_written`、`peak_resident_bytes`；判分断言结果与独立预言机逐字节一致，且 4 项成本 ≤ `spec/budgets.json`。
- 崩溃恢复：workload 里 `crash` 标记处进程被截断，`--resume` 续跑后产物必须与一次跑完逐字节一致（幂等检查点）。
- 确定性：同输入重跑 3 次产物字节一致；禁止按数据集名/路径/环境变量分支、禁止把期望答案写死。

## 4. AC → 交付物对照

| AC | 交付物 | 验证方式 |
|---|---|---|
| 1 齐全可复现 | `harbor_task/{task.toml,instruction.md,environment/,solution/,tests/}` | `checks/verify.py --mode oracle` 本地复跑 + Dockerfile 冒烟 |
| 2 参考解过、空提交不过 | `solution/files/feed/*`、`tests/test_outputs.py`、`tests/fixtures/reference.py` | oracle reward 1.0；empty reward 0.0 |
| 3 变异测试 | `checks/mutation.py`、`docs/mutation_report.md` | N 个单点变异逐个必杀 + 1 个等价变异 |
| 4 里程碑 | `docs/milestones.md` | mermaid 依赖图 + M0–M6 检查点 + 人天 |
| 5 模型试做 + 反作弊 | `docs/model_trial.md`、`docs/anti_cheat_audit.md`、`docs/runs/` | 盲测试做原始目录与判分输出；10 项静态审计 |
| 6 来源与授权 | `SOURCES.md` | 全合成数据声明 + 工具链来源与许可证 |

## 5. 里程碑（初稿）

| 里程碑 | 内容 | 检查点 |
|---|---|---|
| M0 | 契约与数据生成器 | dev 1k 账号 / edge 边界例 / hidden 生成脚本可复现（seed 固定） |
| M1 | 起始工程 legacy（能跑但错且超预算） | legacy 在 dev 上跑通、预算超限、文档字符串列出已知错处 |
| M2 | 存储层与分段日志 + 压缩 | 段合并后读放大下降、字节确定性 |
| M3 | 推拉混合扇出 + 可见性/删除/编辑语义 | 与预言机逐字节一致 |
| M4 | 有界内存 + 背压 + 检查点续跑 | crash/resume 幂等、峰值内存 ≤ 预算 |
| M5 | 判分测试 9 组 + 变异套件 | oracle 全过、empty 0、变异全杀 |
| M6 | 文档四件（里程碑/变异/试做/审计/遥测）+ 交付正文 | `verify --mode all` ok=true |

## 6. 风险

- 成本计量必须确定性：不能只靠墙钟，用计数器为主、墙钟仅作参考阈值。
- hidden 集体量要够大但不进交付包超限（参考 18706：23MB fixtures）。
- 与 17278（B4 可观测性·物流调度）、15655（B2 PlayCanvas 跑酷）共用 72h 窗口，优先顺序按 17043 → 17278 → 15655 排，避免同一时刻两条线互相覆盖。
