# 社交内容平台 · 关注流时间线的扇出与容量工程

`/app` 下是一个社交内容平台的「关注流（follow feed）」服务，目前只有一份能跑但过不了容量评审的
legacy 实现 `feed/legacy.py`。你要在不改变对外契约（输入目录布局、CLI、输出文件名与字段）的前提下，
把它重构成一个在给定成本预算内产出**与规范逐字节一致**结果的时间线服务。

- 运行时：`python:3.11-slim`，**纯标准库**，运行期与判分期都不联网、不装包。
- 交付目录：所有代码留在 `/app/feed/`，入口保持 `python3 -m feed.cli`。
- 计时与计量：`feed/storage.py` 是平台提供的成本计量层（有界页缓存 + 计数器）。**该文件必须保持
  逐字节不变**（判分器核对它的 sha256），所有持久化中间状态都必须经它读写，计数器会对照预算检查。

## 1. 输入目录

```
<dir>/
  spec/fanout.json       {"page_size_entries", "celebrity_follower_threshold",
                          "segment_max_entries", "default_limit", "max_limit", "version"}
  spec/budgets.json      {"limits": {"entries_scanned", "page_reads", "bytes_written",
                          "wall_clock_seconds", "peak_rss_bytes"}, "version"}
  graph/users.csv        user_id,handle,status,created_at          status ∈ active|suspended
  graph/follows.csv      follower_id,followee_id,followed_at,unfollowed_at（unfollowed_at 可为空）
  graph/blocks.csv       blocker_id,blocked_id
  graph/mutes.csv        muter_id,muted_id
  posts/posts_00.jsonl…  事件流（JSON Lines，行号从 1 开始，空行不计数）
  requests/requests.csv  request_id,viewer_id,as_of,cursor,limit
```

`dev`（`/app/data/dev`）是可见数据集，另有 `edge`（每条规则一个最小例子）与 `hidden`（大集）
两份在判分时才出现，三份都要过。

事件形状（`event_type` ∈ `post_created | post_edited | post_deleted | visibility_changed | reaction`）：

```json
{"event_id":"e0001","event_time":"2026-01-01T08:00:00","event_type":"post_created",
 "post_id":"p0001","author_id":"u0001","created_at":"2026-01-01T08:00:00",
 "text":"…","visibility":"public"}
{"event_id":"e0002","event_time":"2026-01-05T08:00:00","event_type":"reaction",
 "post_id":"p0001","kind":"like","delta":3}
```

时间戳一律 `YYYY-MM-DDTHH:MM:SS`（19 字符，且必须是真实存在的日期时间）；`as_of` 是 `YYYY-MM-DD`。

## 2. CLI 契约（不许改）

```
python3 -m feed.cli run --input <dir> --out <dir> [--as-of YYYY-MM-DD] [--resume]
```

- `--as-of` 给出时，覆盖每个请求行里的 `as_of`（文档里的 `as_of` 字段也要写成覆盖后的日期）。
  取值不是合法 `YYYY-MM-DD` 时退出码 **2**，不许抛 traceback。
- 正常结束退出码 0。
- 故障注入：环境变量 `FEED_CRASH_AFTER=k` 表示“写完第 k 个请求的 timeline 文件之后立刻硬崩”
  （退出码 **137**，不写完成标记、不写 metrics）。随后用同一 `--out` 加 `--resume` 续跑，
  结果必须与一次跑完**逐字节一致**。

## 3. 输出目录

```
<out>/timelines/<request_id>.json   每个请求一个文档（requests.csv 里的每个 request_id）
<out>/rejects.csv                   表头 source_file,row_no,event_id,event_type,reason_code,detail
                                     （source_file 写相对输入目录的路径，如 posts/posts_01.jsonl）
<out>/metrics.json                  {"store": {...计数器...}, "requests": N, "entries_served": N,
                                     "rejects": N, "limits": {... budgets.json 的 limits 原样...},
                                     "complete": true, ...}
<out>/state.json                    {"complete": true, ...}
```

timeline 文档（键名固定，`json.dump(..., ensure_ascii=False, sort_keys=True, indent=2)` + 换行）：

```json
{"request_id":"r0001","viewer_id":"u0026","as_of":"2026-02-20",
 "entries":[{"post_id":"p0009","author_id":"u0015","author_handle":"@user_0015",
             "created_at":"2026-02-19T10:00:00","text":"…","visibility":"public",
             "reactions":{"like":3,"comment":0,"repost":0}}],
 "next_cursor":"v1:2026-02-19T10:00:00|p0009"}
```

- `entries` 按 `(created_at, post_id)` **降序**，同秒内以 `post_id` 字符串降序定序。
- 失败请求也要写文档：`{"request_id","viewer_id","as_of","error","entries":[],"next_cursor":null}`，
  `error` ∈ `invalid_date | unknown_viewer | invalid_limit | invalid_cursor`（判定顺序见 §4.4）。
- `next_cursor` 形如 `v1:<最后一条的 created_at>|<最后一条的 post_id>`；**只有当该请求还有更多可见
  条目时**才非 null（恰好取完不许给游标）。
- 游标是**开区间**：带游标请求返回 `(created_at, post_id)` 严格小于游标键的条目。

## 4. 规则（判分用的预言机就是按这些规则逐条实现的，任何一条不符都会逐请求比对失败）

### 4.1 解析与 rejects
逐文件（`posts/` 下文件名按字典序）、逐行（`row_no` 从 1 起，空行不计数）：

| reason_code | 触发条件 |
|---|---|
| `malformed_record` | 行不是合法 JSON，或不是 JSON 对象 |
| `missing_field` | 缺 `event_id` / `event_time` / `event_type` / `post_id`；或 `post_created` 缺 `author_id`/`text`/`created_at`/`visibility`；或 `post_edited` 缺 `text`；或 `visibility_changed` 缺 `visibility` |
| `invalid_datetime` | `event_time` 或 `created_at` 不是合法的 19 位时间戳 |
| `unknown_event_type` | `event_type` 不在 5 个枚举内 |
| `unknown_user` | `post_created` 的 `author_id` 不在 users.csv |
| `unknown_post` | `post_edited`/`post_deleted`/`visibility_changed`/`reaction` 指向未成功入库的 `post_id` |
| `duplicate_event_id` | `event_id` 此前已出现过（**被拒的行也占用该 id**） |
| `duplicate_post_id` | `post_created` 的 `post_id` 已经存在 |
| `unknown_visibility` | `visibility` 不在 `public|followers|private` |
| `unknown_reaction_kind` | `kind` 不在 `like|comment|repost` |
| `invalid_delta` | `reaction` 的 `delta` 不是整数（`"1"`、`true`、`1.5` 都算非法；缺省为 1） |

- `event_id` 缺失/重复的判定先于其它字段；`event_id`、`event_type` 两列写该行原文里的值（缺失或该行
  解析不出对象就写空串），`reason_code` 与 `detail` 按下面的表逐字写，预言机会逐列比对。
- `detail` 列取值（**逐字一致**，不加引号、不做 JSON 编码）：

  | reason_code | detail 写什么 | 例 |
  |---|---|---|
  | `malformed_record` | 不是合法 JSON 写 `json`；是合法 JSON 但不是对象（数组/字符串/数字/`null`）写 `json_not_object` | `json`、`json_not_object` |
  | `missing_field` | 缺的那个字段名 | `event_id`、`text` |
  | `invalid_datetime` | 出错的时间字段名 | `event_time`、`created_at` |
  | `unknown_event_type` / `unknown_visibility` / `unknown_reaction_kind` / `unknown_user` / `duplicate_event_id` / `duplicate_post_id` / `unknown_post` | 触发值原文（字符串去首尾空白） | `weird_event`、`friends`、`u9999`、`p0020` |
  | `invalid_delta` | `delta` 的值转字符串：字符串原样（`"1"` → `1`）、`true` → `true`、数字原样（`1.5` → `1.5`）、`null` → 空串、对象/数组 → 空串 | `1`、`true`、`1.5` |

- 字符串类字段（`event_id`、`event_time`、`event_type`、`post_id`、`author_id`、`created_at`、
  `visibility`、`kind`）在判定与比较前一律去掉首尾空白；`detail` 里回写的是去空白后的值。
- 判定顺序：`event_id` 缺失 → 重复 → `event_time`/`event_type`/`post_id` 缺失 → `event_time` 非法 →
  未知类型 → 类型专属校验（按上表自上而下）。
- 被拒事件不产生任何状态变化。

### 4.2 as_of 快照
`cutoff = as_of 的次日 00:00:00`。所有状态（编辑过的正文、删除标记、可见性变更、反应计数）只累计
`event_time < cutoff` 的事件，按 `(event_time, 入库序号)` 升序应用。因此同一条帖在不同 `as_of`
下可以是不同正文/可见性/计数。

`reactions` 的三个计数（`like` / `comment` / `repost`）都从 0 开始，按 `event_time < cutoff` 的 `reaction`
事件累加 `delta`（缺省 1）之后**整体取非负**：先把该帖该 kind 的所有 delta 求和，再 `max(0, 和)`。
不是每加一次就截断——例如先 `-5` 再 `+3`，结果是 `0`（和为 `-2`），不是 `3`。

### 4.3 可见性
一个 `viewer` 在 `as_of` 当天的关注流 = 同时满足以下全部条件的帖子：

1. 帖子 `created_at < cutoff`；且到截止时刻未被删除、当前可见性不是 `private`；
2. 作者在 users.csv 里且 `status == "active"`（停用账号的帖子全部不可见）；
3. `viewer` 屏蔽了作者、作者屏蔽了 `viewer`、或 `viewer` 静音了作者 → 排除；
4. 作者就是 `viewer` 本人 → 直接可见（不受关注关系与 2/3 里的屏蔽限制之外的其它规则影响，
   但 1 与 2 仍然适用）；
5. 否则必须存在一条关注关系 `viewer → 作者`，满足 `followed_at <= 帖子 created_at` 且
   （`unfollowed_at` 为空 或 `created_at < unfollowed_at`）。注意比较的是**帖子发布时间**，
   不是 as_of：关注只对其后才发的帖子生效，取关也不抹掉取关前已发的帖子。
   `followed_at` 必须 `< cutoff` 才算“当天已关注”。

- **`status` 只在「作者」一侧生效**：`viewer` 自己是停用账号（`status != "active"`）照样能查，返回的集合
  与 active 查询者同一套规则；反过来 viewer 看自己发的帖子时，作者就是本人，第 2 条仍然适用（停用账号
  自己的帖子对自己也不可见）。

`next_cursor` 的键、排序、分页都建立在这个可见集合之上。

### 4.4 请求处理顺序
`request_id` 全空 → 不发文档；非空则依次判定（先命中先返回，后面的规则不再看）：

1. `as_of`（含 `--as-of` 覆盖）不是合法日期 → `invalid_date`
2. `viewer_id` 不在 users.csv → `unknown_viewer`
3. `limit` 为空 → 用 `spec.default_limit`；非整数或 `<= 0` → `invalid_limit`；
   否则截到 `spec.max_limit`（`limit=500` 用上限）
4. `cursor` 非空且不能解析成 `v1:<合法时间戳>|<非空 post_id>` → `invalid_cursor`

## 5. 成本预算（`spec/budgets.json` 的 `limits`，三项计数器取自 `metrics.json.store`）

| 指标 | 含义 | 来源 |
|---|---|---|
| `entries_scanned` | 存储层读出的条目数 | `store.stats()` |
| `page_reads` | 被启动的页数（每 `page_size_entries` 条一页） | `store.stats()` |
| `bytes_written` | 写入段文件的字节数 | `store.stats()` |
| `wall_clock_seconds` | 整次运行墙钟 | 判分器外部测量 |
| `peak_rss_bytes` | 进程峰值常驻内存 | 判分器外部测量 |

超出任何一项即判失败。**三项 store 计数器必须是真实发生的读写**：判分器会在自己的进程里用
`feed.storage.Store` 的包装类重新数一遍 `entries_scanned` / `page_reads` / `bytes_written`，
并要求与 `metrics.json.store` 逐项相等；三项里有任何一项为 0（例如把全部状态留在内存里、
不走 `Store` 落盘）按「未计量」判失败。帖子日志、收件箱段、检查点这些中间状态都要经 `Store` 读写。

`hidden` 集的 `max_limit`、`page_size_entries`、`celebrity_follower_threshold`
与 dev 不同，**不要把这个数据集上的常数写死**——从 `spec/fanout.json` 读。

legacy 被点名的毛病（`feed/legacy.py` 的文档字符串里也有同样一份清单）：全部帖事件载入内存后逐请求
全表重扫；忽略 `as_of`；忽略 blocks/mutes；不校验、不产出 rejects、重复 event_id 应用两次；只按
`created_at` 排序；忽略 cursor；不管 limit 上限；每次全量重写收件箱、从不压缩；`--resume` 从零重跑。

## 6. 判分（`tests/test_outputs.py`，80 条 CHECK）

`edge`、`dev`、`hidden` 三份数据集各跑一次，逐请求把文档与独立预言机比对（`hidden` 有 1260 个请求、
600 账号、24 个大 V 作者），再查 `rejects.csv` 逐行相等、预算、确定性、崩溃续跑、`--as-of` 覆盖、
计量层未改、以及一份**判分时才生成的扰动数据集**（防止写死答案）。任何一条 CHECK 失败，reward 记 0。

## 7. 你要交什么

改 `/app/feed/` 下的代码，让 `python3 -m feed.cli run --input <dir> --out <dir>` 在三份数据集上都通过。
`solve.sh` 之类的安装脚本不需要你写；判分器直接在 `/app` 下执行 CLI。
