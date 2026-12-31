# 17043 来源与授权说明（SOURCES）

## 结论

| 项 | 结论 |
|---|---|
| 第三方素材 | **零**。没有下载、没有引用、没有内嵌任何第三方代码、数据、字体、图片、文档 |
| 开源依赖 | **零**。纯 Python 标准库（`argparse` `bisect` `csv` `datetime` `hashlib` `heapq` `json` `os` `sys` `time`） |
| 数据来源 | **全部合成**。由本包自带生成器 `tools/gen_data.py`（固定 seed）生成 dev / edge / hidden 三套；`tests/fixtures/reference.py` 是独立预言机 |
| 真实个人信息 | **零**。账号是 `u0001…` 假 ID + `@user_0001` 假 handle，帖文由词表随机拼，不含任何真实人、机构或内容 |
| 生产数据 / 客户数据 | **零**。没有真实社交平台数据、没有客户数据 |
| 许可证 | MIT（包内全部文件由本次交付原创，可自由使用、修改、再分发） |
| 作者 | 接单参谋（王建岐团队）· 2026-12-31 |

## 数据是怎么生成的

```bash
cd ~/clawhunt/17043
python3 tools/gen_data.py dev    /tmp/regen/dev
python3 tools/gen_data.py edge   /tmp/regen/edge
python3 tools/gen_data.py hidden /tmp/regen/hidden
```

生成器只用标准库、只用固定种子（dev `seed=17043`，hidden `seed=99431`），**不联网**；
两次生成逐字节相同（已用 `diff -r` 复核：除 `spec/budgets.json` 外所有文件一致）。

| 集 | 账号 | 大 V | 帖事件 | 请求 | 关注阈值 / 页大小 / 段上限 | 说明 |
|---|---|---|---|---|---|---|
| edge | 12 | 1（u0001，5 粉） | 46 条（含 14 条故意非法） | 16 | 4 / 8 / 16 | 每条规则一个最小例子：关注时间窗、取关、屏蔽、静音、停用账号、私密帖、重复 event_id、重复 post_id、未知类型、非法时间戳、非法 delta、游标、非法 as_of、未知 viewer、limit=0、limit=500、created_at 恰在 cutoff |
| dev | 90 | 6 | 420 | 40（+4 条游标链） | 10 / 64 / 64 | 可见数据集 `/app/data/dev` |
| hidden | 600 | 24 | 4000 | 1200（+60 条游标链） | 50 / 32 / 128 | 判分时才出现；`max_limit=100`，含 limit=200 的请求以考上限截断 |

三套数据的 `spec/budgets.json` 上限按参考解实测值留 2–4 倍余量：

| 集 | entries_scanned | page_reads | bytes_written | wall | peak RSS |
|---|---|---|---|---|---|
| edge | 400 | 200 | 50,000 | 5 s | 128 MB |
| dev | 4,000 | 1,200 | 400,000 | 5 s | 128 MB |
| hidden | 120,000 | 32,000 | 6,000,000 | 15 s | 200 MB |

- `environment/app/data/dev/` 是**可见输入**；`tests/fixtures/hidden_case` 与 `edge_case` 在判分容器里才出现，做题容器里看不到。
- `tests/fixtures/reference.py`（395 行）是独立预言机：暴力全量重算，与 `solution/files/feed/` 不共享代码、不共享模块。

## 参考文献（只作设计常识，未拷贝任何代码或文本）

- 「推拉混合」时间线扇出（push for normal authors, pull for high-fan-out authors）是社交产品公开的
  通用工程做法；本包的所有规则、数据结构、命名、数据均为原创，没有引用任何具体实现。
- 分页游标用 `(created_at, post_id)` 复合键做开区间下界，是通用的 keyset pagination 手法。

## 授权

包内全部文件（题面、起始工程、参考解、判分器、预言机、生成器、文档）由接单参谋为王建岐团队在
本单（ClawHunt problem 17043）中原创完成，按 MIT 许可交付给买方，可自由使用、修改、再分发。
