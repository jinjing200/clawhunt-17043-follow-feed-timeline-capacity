# 17043 里程碑拆解 · 依赖图 · 检查点

题：社交内容平台「关注流时间线」的扇出与容量工程（B4 性能与容量工程 · 社交内容 · 困难）。
工作量以「一个人、纯标准库、不联网」估，合计约 4.0 人天（与 `task.toml` 的
`expert_time_estimate_hours = 4.0` 对应：一名熟悉存储与扇出的高级工程师 0.5 天）。

## 依赖图

```mermaid
graph TD
    M0["M0 契约与数据生成器<br/>gen_data.py + reference.py"] --> M1["M1 起始工程 legacy<br/>能跑但错且超预算"]
    M0 --> M2["M2 存储层：作者日志 + 分段收件箱<br/>+ page_size/segment_max 生效"]
    M2 --> M3["M3 推拉混合扇出<br/>大 V 拉、小号推"]
    M2 --> M4["M4 服务阶段：游标开区间 + 堆归并<br/>+ 可见性/编辑/删除/反应 as_of 快照"]
    M3 --> M4
    M4 --> M5["M5 预算标定 budgets.json<br/>+ 崩溃续跑 FEED_CRASH_AFTER 137"]
    M1 --> M6["M6 判分器 test_outputs.py<br/>80 CHECK / 9 组"]
    M4 --> M6
    M5 --> M6
    M6 --> M7["M7 变异测试 18 杀 + 2 等价<br/>静态审计 12 探针"]
    M7 --> M8["M8 文档：里程碑 / 试做 / 审计<br/>/ 变异报告 / 遥测 / 来源"]
```

## 里程碑、检查点、估时

| 里程碑 | 内容 | 完成判据（检查点） | 估时 |
|---|---|---|---|
| M0 | 契约冻结 + 数据生成器 `tools/gen_data.py` + 独立预言机 `tests/fixtures/reference.py` | 三套数据可由固定 seed 逐字节重生（dev 40 请求 / edge 16 / hidden 1260 请求、600 账号、24 大 V、13,339 行事件（4,002 条 post_created））；预言机单跑 ≤ 5 s | 0.6 人天 |
| M1 | 起始工程 `environment/app/feed/legacy.py` | legacy 在 dev 上跑通并写出全部文件；**故意**超预算（hidden `bytes_written` 39,611,685 vs 预算 6,000,000）且结果错；文档字符串列 8 条已知缺陷 | 0.3 人天 |
| M2 | 存储层：作者日志 `logs/<author>.jsonl` + 小号收件箱 `inbox/<viewer>/seg-*.jsonl`，每段 ≤ `segment_max_entries` | `page_reads`/`entries_scanned`/`bytes_written` 降到预算量级；同输入重跑字节一致 | 0.5 人天 |
| M3 | 推拉混合扇出：粉丝数 ≥ `celebrity_follower_threshold` 的作者只写作者日志、查询时拉 | hidden 的 `bytes_written` 2,638,038（≤ 6,000,000），`segments_written` 1,160（legacy 14,304） | 0.5 人天 |
| M4 | 服务阶段：`as_of` 快照（`event_time < 次日 00:00:00`）、编辑/删除/可见性/反应、屏蔽/静音/停用、关注窗口、`(created_at, post_id)` 降序、开区间游标、limit 默认与上限 | 三套数据集 1316 个请求文档与预言机 **逐字节相等**；`rejects.csv` 逐行相等 | 0.8 人天 |
| M5 | 预算标定 + 崩溃续跑 | `--as-of` 覆盖生效、非法日期退出码 2；`FEED_CRASH_AFTER=k` 退出 137，`--resume` 后与一次跑完逐字节一致 | 0.4 人天 |
| M6 | 判分器 `tests/test_outputs.py`（80 条 CHECK / 9 组）+ `tests/test.sh` | oracle `reward=1.0` 80/80；legacy `reward=0.0` 35/80；空白 `/app` 也是 0.0 | 0.5 人天 |
| M7 | 变异测试 + 静态反作弊审计 | 18 个单点变异 **18/18 被抓**，2 个等价变异仍 80/80；12 个审计探针 12/12 | 0.3 人天 |
| M8 | 文档与交付正文 | 本文件 + `model_trial.md` + `anti_cheat_audit.md` + `mutation_report.md` + `telemetry.md` + `SOURCES.md` + `meta-files.json` 逐条一致 | 0.2 人天 |

合计 ≈ 4.1 人天。

## 关键路径

`M0 → M2 → M4 → M6 → M7 → M8`。M1（legacy）与 M3（推拉混合）都挂在主链上但不是阻塞点：
legacy 任何时候都能补；推拉混合如果先做对了正确性但超预算，判分会在 E_budgets 组精确指出是
`bytes_written`（写入放大）还是 `entries_scanned`（读放大）超标，不需要人工定位。

## 风险与对策（已落地）

| 风险 | 对策 |
|---|---|
| 成本指标不客观（靠墙钟） | 主判别用 `Store` 的 `entries_scanned` / `page_reads` / `bytes_written` 三个确定性计数器；墙钟与峰值 RSS 由判分器**外部**测量并留 5–10× 余量 |
| 做题者在 `storage.py` 上动手脚 | `storage.py` 出厂 sha256 写进判分器（I-storage-sha），静态审计 P-07/P-08 双查 |
| 把答案写死 | 判分时才生成的**扰动数据集**（改正文、删一条大 V 帖、加 2 个请求）必须与预言机一致（I-probe-*） |
| 换 hash seed 后顺序漂移 | 两次运行分别用 `PYTHONHASHSEED=0` 与 `987`，timelines 逐文件 sha256 相等（F-dev-*） |
| 崩溃续跑只是重新全跑 | 允许重算，但要求 `--resume` 后的字节与一次跑完完全一致，且崩溃点不写完成标记（G-*） |
