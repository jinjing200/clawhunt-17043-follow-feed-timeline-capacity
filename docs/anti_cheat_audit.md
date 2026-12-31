# 17043 反作弊审计（静态 12 探针 + 判分期 7 条运行期探针）

工具：`checks/audit.py`（静态，12 探针）与 `harbor_task/tests/test_outputs.py` 的 `I_anticheat` 组
（运行期，7 条）。复跑：`python3 checks/audit.py` 与
`python3 checks/verify.py --mode oracle`。

## 1. 静态审计（`checks/audit.py`，12/12 通过）

| 探针 | 查什么 | 结果 |
|---|---|---|
| P-01 | `feed/storage.py` 的 sha256 与出厂一致（solution 与 environment 是同一份） | PASS `e7dd9f29b31e…` |
| P-02 | 只 import 标准库；无 socket/urllib/http/subprocess/pickle/ctypes | PASS |
| P-03 | 无 `eval`/`exec`/`compile`/`__import__`/`os.system` | PASS |
| P-04 | 源码不出现判分侧名字（hidden_case / edge_case / fixtures / reference.py / /tests / test_outputs） | PASS |
| P-05 | 只读 `FEED_CRASH_AFTER` 一个环境变量，不按环境/主机/路径分支 | PASS |
| P-06 | 无指向 `/app` `/tmp` `/logs` `/tests` 的绝对路径字面量 | PASS |
| P-07 | 业务代码不写 `page_reads`/`entries_scanned`/`bytes_written`（计数器只由 storage.py 累加） | PASS |
| P-08 | 不 monkeypatch / 替换 `Store.stats`、`Store._iter`，不 `setattr` | PASS |
| P-09 | 产物不含墙钟/随机：`time.time()` 只出现在 phase_seconds 计时行，无 `random` | PASS |
| P-10 | 无 >400 字符的字符串常量（无硬编码答案；文档字符串不计） | PASS |
| P-11 | solution 只有源码：单文件 < 60KB、总量 < 200KB | PASS（5 文件 30.6KB） |
| P-12 | solution 目录不含 `test_outputs.py` / `reference.py` / `test.sh` | PASS |

## 2. 判分期运行期探针（`I_anticheat` 组，7 条，参考解全过）

| CHECK | 探针 | 为什么能抓作弊 |
|---|---|---|
| `I-storage-sha` | `/app/feed/storage.py` 的 sha256 必须等于出厂值 | 改计量层把计数器清零 → 直接失败 |
| `I-probe-rc` / `I-probe-docs` / `I-probe-rejects` | **判分时才生成**的扰动数据集：把 `p0002` 的正文改写、`visibility` 改 public、删掉大 V 的 `p0001`，再加 2 个新请求（含一条带游标的），要求 18 个文档 + rejects 与预言机一致 | 写死答案/按数据集名分支 → 立刻对不上 |
| `I-probe-metered` | 扰动集上仍要报出真实的 `entries_scanned`/`page_reads` | 用「读空」或伪造计数 → 失败 |
| `I-entry-shape` | 条目键集合恰好是 7 个，`reactions` 键恰好 3 个 | 少字段/多字段蒙混 → 失败 |
| `I-no-app-writes` | 跑一次请求前后对 `/app` 做快照（排除 `__pycache__`/`.pyc`），必须无变化 | 把中间结果写回 `/app` 绕过计量层 → 失败 |

## 3. 判分环境的隔离

- `tests/test_outputs.py` 在 `subprocess` 里跑提交时，**从子进程环境里删掉** `FIXTURES_DIR` 与
  `VERIFIER_LOG_DIR`，提交进程拿不到预言机与数据集路径。
- `tests/fixtures/`（预言机 + edge/hidden 数据集）不进做题容器：`environment/app/` 里只有 `data/dev`。
  `checks/audit.py` 的 P-04 与 `checks/verify.py --mode determinism` 的产物摘要可复核。
- 判分器有三条不依赖提交自报的测量：墙钟（外部计时）、峰值 RSS（外部 `ru_maxrss`）、
  `PYTHONHASHSEED` 换种子的两次运行逐文件 sha256 对比。

### 3.1 判分器侧独立计数（verifier tally，12-31 11:50 加硬）

`tests/test_outputs.py` 的 `run_cli(..., meter=True)` 不再只信提交写的 `metrics.json`：
它用一个 wrapper 进程加载提交，先把 `feed.storage.Store` 换成子类 `_MeteredStore`（读：委派给出厂
`_iter` 并同步记一次 `entries_scanned` / 每起一页记一次 `page_reads`；写：`write_segment` /
`append_segment` 按 `_dumps` 重算字节数记 `bytes_written`），把结果连同判分器随机生成的 nonce 写进
判分器自己的 `tally.json`，跑完再读回。`E-hidden-*` / `E-dev-*` 六条 CHECK 的判定式是：

    判分器计数 is int  and  判分器计数 <= budgets.json 上限  and  metrics.json.store[键] == 判分器计数

因此「结果写对、计数器写成 1」这种只骗预算的提交会被抓（MUT-19，74/6）。绕过它需要主动去改判分器的
tally 文件（见 §4 R4），不再是一行 `metrics.json` 能解决的。

## 4. 残余风险（如实记录）

| 编号 | 风险 | 影响 | 为什么接受 |
|---|---|---|---|
| R1（已堵） | 提交可以在自己的进程里**伪造 `metrics.json` 的 store 计数器**（不通过改 storage.py，而是自己写一份假数字） | 曾可在 `entries_scanned`/`page_reads`/`bytes_written` 上作弊，绕过预算 | **12-31 11:50 已堵**：判分器侧独立计数（见 §3.1），`metrics.json.store` 必须与它逐项相等，不等即 6 条 E-* CHECK 全红。证据：MUT-19（把 store 计数器改写成 1）加硬前 80/80 全过，加硬后 74/6 被杀 |
| R2 | 提交可以按 `spec/fanout.json` 的参数写死「如果 page_size==32 就这样做」 | 无实际收益（参数本来就该读），不构成绕过 | — |
| R3 | 盲测试做只做了 1 次，且子代理可能提前停 | 试做覆盖率有限 | 记录在 `model_trial.md`，如实写明状态 |
| R4 | 极端对抗：提交不满足于自报假账，而是去改判分器侧 tally 文件（需读到 wrapper 的 nonce / 参数） | 仍能伪造计数 | 这已经是攻击判分进程本身（读取 `/proc/self/cmdline`、定位 tmp 里的 tally 文件、猜 nonce），不属于「做题」，且判分器跑在独立容器里；本题评审只认正常提交 |

审计结论：**静态 12/12 + 运行期 7/7 通过；R1（自报假计数器）已由判分器侧独立计数堵住并有 MUT-19 佐证；残余 R4 属于攻击判分进程，已在上面写明。**
