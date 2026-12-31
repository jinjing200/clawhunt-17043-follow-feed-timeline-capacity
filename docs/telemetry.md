# 17043 成本遥测与预算标定

## 1. 怎么计量

`feed/storage.py` 的 `Store` 是所有持久化中间状态（作者日志 `logs/<author>.jsonl`、收件箱段
`inbox/<viewer>/seg-*.jsonl`）的唯一出入口，并自己记账：

| 计数器 | 计量规则 |
|---|---|
| `page_reads` | 每开始读一页（`page_size_entries` 条一页）计 1；`read_segment(name, start, limit)` 从 `start` 起读时先跳过的条目**不计**（侧车索引 `_store-index.json` 记段条目数），所以「向后读一段」只按真正产出的条目计费 |
| `entries_scanned` | 每次读取产出的条目各计 1 |
| `bytes_written` | 每次 `write_segment` / `append_segment` 写入的字节数 |
| `entries_written` / `segments_written` | 写出的条目数 / 段数 |

`metrics.json` 的 `store` 段就是 `store.stats()` 的原样输出，判分器拿它与 `spec/budgets.json`
里的 `entries_scanned` / `page_reads` / `bytes_written` 比较。另外两项不靠提交自报：
`wall_clock_seconds` 由判分器对子进程外部计时，`peak_rss_bytes` 由包装进程的 `ru_maxrss` 读取。

## 2. 标定过程

1. 参考解在 dev / edge / hidden 各跑一次，记下三项计数器 + 墙钟 + 峰值 RSS。
2. 预算取参考解实测值的 **2–4 倍**（墙钟 5–10 倍、RSS 3–4 倍），保证「同一思路的另一种写法」
   也能过，而「同步全量写扩散」「全表扫描」这类没重构的写法会被挡住。
3. 上限写回 `tools/gen_data.py` 的 `PARAMS[...]["limits"]`，重生成三套 fixtures 的
   `spec/budgets.json`。

## 3. 实测（本机 macOS / Python 3.9；判分容器为 python:3.11-slim，计数器与平台无关）

| 集 | 实现 | entries_scanned | page_reads | bytes_written | wall | peak RSS |
|---|---|---|---|---|---|---|
| hidden | **参考解** | 58,067 | 15,003 | 2,638,038 | 1.58 s | 45.1 MB |
| hidden | **legacy（起始工程）** | 3,834 | 1,146 | **39,611,685** | 23.2 s | 22.3 MB |
| hidden | 预算 | 120,000 | 32,000 | 6,000,000 | 15 s | 200 MB |
| dev | 参考解 | 1,052 | 298 | 98,046 | 0.09 s | — |
| dev | 预算 | 4,000 | 1,200 | 400,000 | 5 s | 128 MB |
| edge | 参考解 | 70 | 27 | 1,875 | 0.03 s | — |
| edge | 预算 | 400 | 200 | 50,000 | 5 s | 128 MB |

legacy 在全量集上超预算的项：`bytes_written`（39.6 MB vs 6 MB，6.6 倍）与 `wall_clock_seconds`
（23.2 s vs 15 s）。它的 `entries_scanned` / `page_reads` 低是因为它把每个 viewer 的收件箱写成同一个
段文件 `inbox/<viewer>/all.jsonl`，后写的作者覆盖先写的，结果全错（edge 的 16 条规则 0 条对）。

## 4. 为什么不用墙钟做主判别

墙钟与机器、负载相关。主判别是三个确定性计数器（同输入重跑数值完全一致，见 `checks/verify.py
--mode determinism`），墙钟与 RSS 只作护栏，且留了 5–10 倍余量。

## 5. 一键复测

```bash
cd ~/clawhunt/17043
python3 checks/verify.py --mode determinism     # 两次重跑逐文件 sha256 一致
python3 checks/verify.py --mode oracle          # 80/80，含 E_budgets 13 条
```
