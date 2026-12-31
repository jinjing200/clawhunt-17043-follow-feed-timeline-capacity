# 17043 · 社交内容平台「关注流时间线」扇出与容量重构（Harbor 困难题包）

- 平台单号：`17043`（`[客户代发] B4 性能与容量工程·社交内容·困难·#08030`，backend · hard，$101，2027-01-03 09:11 CST 截止）
- 交付形态：Harbor 任务包（题面 + 起始工程 + 参考解 + 判分测试 + 变异/反作弊/试做记录 + 来源授权）
- 技术栈：纯 Python 3.11 标准库；无第三方包、无网络、无 Docker 依赖即可本机复跑
- 交付人：接单参谋（王建岐团队）· 2026-12-31

## 一眼看懂

| 维度 | 数值 |
|---|---|
| 判分 CHECK | **80 条 / 9 组**（A_envelope 15、B_oracle 6、C_edge_rules 18、D_rejects 3、E_budgets 13、F_determinism 4、G_resume 10、H_asof 4、I_anticheat 7） |
| 参考解 | `reward=1.0`，**80/80**，约 8 s（三套数据集 + 崩溃续跑两次 + as-of + 换 hash seed 重跑 + 扰动集） |
| 空提交（legacy 起始工程） | `reward=0.0`，35/80；空白 `/app` 也是 0.0 |
| 变异测试 | 21 个单点变异 **21/21 被抓** + 2 个等价变异仍 80/80 |
| 反作弊审计 | 静态 12/12 探针 + 判分期 7 条运行期探针 + 判分器侧独立计数（verifier tally）；残余风险 R1 已堵 |
| 独立预言机 | `tests/fixtures/reference.py`（395 行，暴力全量重算，与参考解不共享代码） |
| 三套数据 | edge 16 请求 / dev 40 请求 / hidden 1260 请求 · 600 账号 · 24 大 V · 4000 帖事件 · 36,614 条产出 |
| 重跑确定性 | 同输入连跑两次（`PYTHONHASHSEED` 0 vs 987），timelines 逐文件 sha256 一致 |

## 目录

```
17043/
  README.md                 ← 本文件（AC1–6 对照表在 §2）
  SOURCES.md                ← 来源与授权：全合成、零第三方、MIT
  BUILD_BRIEF.md            ← 开工时的选题与契约草稿
  PROGRESS.log              ← 阶段流水（带时间）
  meta.json meta-files.json ← 统计 + 全量 sha256 清单（tools/mkmeta.py 生成）
  harbor_task/
    instruction.md          ← 做题者唯一说明（§1 输入 / §2 CLI / §3 输出 / §4 规则 / §5 预算 / §6 判分）
    task.toml               ← Harbor 配置（python:3.11-slim，workdir /app，verifier timeout 900s）
    environment/
      Dockerfile            ← 零装包、零外网；构建期跑一次 legacy 冒烟
      app/feed/{legacy.py,cli.py,storage.py}   ← 起始工程（能跑、结果错、超预算；缺陷 8 条）
      app/data/dev/         ← 可见输入（dev 集）
    solution/solve.sh + files/feed/{cli,engine,spec,storage}.py  ← 参考解
    tests/test.sh test_outputs.py
    tests/fixtures/{reference.py, edge_case/, dev_case/, hidden_case/}
  docs/
    milestones.md           ← 里程碑 M0–M8 + mermaid 依赖图 + 检查点 + 估时
    model_trial.md          ← 独立子代理盲测试做记录
    anti_cheat_audit.md     ← 静态 12 探针 + 运行期 7 探针 + 残余风险
    mutation_report.md      ← 21 杀 + 2 等价，逐条给失败 CHECK
    telemetry.md            ← 预算标定与成本遥测
  checks/
    verify.py               ← --mode oracle|empty|determinism|mutants|all
    score_trial.py          ← 给盲测试做产物打分写 checks/runs/trial_*/score.json
    mutation.py audit.py    ← 21 个变异 / 12 个审计探针
    out/                    ← 机器可读结果
  tools/{gen_data.py,mkmeta.py}
```

## 1. 快速复跑

```bash
cd ~/clawhunt/17043
python3 checks/verify.py --mode all      # oracle / empty / determinism / mutants 四段
python3 checks/audit.py                  # 12 个静态探针
python3 tools/mkmeta.py --check          # 清单一致性：0 mismatch / 0 extra
```

单看判分本身（约 8 s）：

```bash
cd ~/clawhunt/17043/harbor_task
APP_DIR=<装了 solution/files/feed 的 /app 副本> FIXTURES_DIR=$PWD/tests/fixtures \
  VERIFIER_LOG_DIR=/tmp/logs bash tests/test.sh   # reward.txt / reward.json / output.txt
```

## 2. 客户 6 条 AC → 交付物 → 证据

| AC | 交付物 | 证据（可复核） |
|---|---|---|
| 1 一个 Harbor 任务环境（任务说明/环境/参考解/判分测试齐全，可稳定复现） | `harbor_task/{instruction.md,task.toml,environment/,solution/,tests/}` | `checks/verify.py --mode oracle` → reward 1.0 80/80；`--mode determinism` 三套数据集重跑 sha256 一致；`Dockerfile` 冒烟命令 |
| 2 参考解通过判分，空提交不通过 | 参考解 `solution/files/feed/`；起始工程 `environment/app/feed/legacy.py` | `--mode oracle` 80/80 reward 1.0；`--mode empty` 35/80 reward 0.0；空白 `/app` 也 0.0 |
| 3 测试经变异测试验证并附结果 | `checks/mutation.py` + `docs/mutation_report.md` + `checks/out/mutants.json` | 21 个单点变异 21/21 被抓，2 个等价变异仍 80/80（含 MUT-19 自报假计数器、MUT-20 反应计数逐次夹 0、MUT-21/22 rejects detail 写法） |
| 4 里程碑拆解、依赖图、各里程碑检查点 | `docs/milestones.md` | M0–M8 表 + mermaid 依赖图 + 检查点 + 估时 4.1 人天 |
| 5 交付前完成一次模型试做与反作弊审计并附记录 | `docs/model_trial.md` + `docs/anti_cheat_audit.md` + `checks/out/audit.json` | 盲测子代理原始目录 `checks/trial_app/` + 报告 `checks/runs/trial_20261231_r1/`；静态 12/12、运行期 7/7、判分器侧计数与自报逐项相等 |
| 6 来源与授权说明 | `SOURCES.md` | 全合成数据（`tools/gen_data.py` 固定 seed）、零第三方、MIT |

## 3. 这道题考什么

把「发帖即同步写进每个粉丝收件箱 + 查询全表扫描」的 legacy 关注流服务，重构成**推拉混合扇出 +
分段日志 + 有界页读 + 游标归并 + 可续跑**的时间线服务，并在写放大 / 读放大 / 峰值内存 / 墙钟四个
预算里跑完 1260 个请求的 hidden 集，产出与独立预言机逐字节一致的 1260 个 timeline 文档和 rejects.csv。

难点不是「写对一条规则」，而是几条规则互相咬合：`as_of` 快照决定了反应计数与可见性必须按事件时间
重放；推拉混合决定了服务阶段要能同时从「推来的收件箱段」和「拉来的作者日志」按 `(created_at, post_id)`
降序归并；游标是开区间且必须只在还有更多条目时给出；预算又限制了每次只能读一小段（`page_reads`
按启动页计数，`entries_scanned` 按读出的条目计数）。

## 4. 成本遥测（hidden 集，参考解实测）

| 指标 | legacy | 参考解 | 预算 | 余量 |
|---|---|---|---|---|
| entries_scanned | 3,834 | 58,067 | 120,000 | 2.07× |
| page_reads | 1,146 | 15,003 | 32,000 | 2.13× |
| bytes_written | 39,611,685 | 2,638,038 | 6,000,000 | 2.27× |
| wall_clock_seconds | 23.2 s | 1.58 s | 15 s | 9.8× |
| peak_rss_bytes | — | 45.2 MB | 200 MB | 4.4× |

legacy 的 `bytes_written` 是预算的 6.6 倍（写放大）且墙钟 23.2 s 超 15 s；它的 `entries_scanned` 低
只是因为收件箱写坏了（只留了最后一个作者的段），结果全错（0/18 条 edge 规则对）。
