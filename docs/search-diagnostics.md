# 搜索诊断留痕（search-diagnostics）

新闻检索出现「有结果但最终 0 条」时，用这个文件定位是哪道过滤吃掉的。对应简报
`brain/briefs/2026-12-12-数据源缺口与口径统一.md` 的 **1-3**。

## 写入位置

默认 `logs/search-diagnostics.jsonl`（JSONL，一行一个事件，超过 5MB 滚动为 `.1`）。

- 关闭：`SEARCH_DIAGNOSTICS=0`
- 换路径：`SEARCH_DIAGNOSTICS_PATH=/path/to/file.jsonl`

实现：`src/services/search_diagnostics.py`；埋点在 `src/search_service.py` 的
`_record_news_search_run()`（每次 provider 调用）与 `_filter_news_response()`（每次日期过滤）。
写盘失败只吞异常，不影响搜索主链路。

## 两类事件

**provider_run** —— 一次 provider 调用

| 字段 | 含义 |
|---|---|
| provider | `SearXNG` / `Tavily` / `SearchCache` 等 |
| operation | 业务动作，如 `search_stock_news`、`search_stock_news_cache` |
| success / error_type / error | 是否成功及失败原因 |
| record_count | 该次实际返回条数 |
| latency_ms / cache_hit | 耗时与是否命中缓存 |

**date_filter** —— 一次时效性过滤

| 字段 | 含义 |
|---|---|
| total / kept | 进入过滤的条数 / 留下的条数 |
| dropped_unknown | 推不出发布日被丢弃（SearXNG + Google News 的典型情况） |
| dropped_old / dropped_future | 超出窗口 / 日期在未来被丢弃 |
| window | 生效的 `[earliest, latest]` 日期范围 |

## 常用查询

```bash
# 最近 20 次「全丢了」的过滤，看是日期未知还是过期
jq -c 'select(.kind=="date_filter" and .kept==0)' logs/search-diagnostics.jsonl | tail -20

# 某个 provider 的成功率与平均返回条数
jq -r 'select(.kind=="provider_run") | "\(.provider)\t\(.success)\t\(.record_count)"' logs/search-diagnostics.jsonl \
  | sort | uniq -c | sort -rn

# 失败的 provider 及错误
jq -c 'select(.kind=="provider_run" and .success==false)' logs/search-diagnostics.jsonl | tail -20
```

## 已知边界

- 只记 provider 层与日期过滤层；低质/广告/零相关那几道过滤仍只写 stdout 日志。
- 没做落库：不加表、不改 schema，避免为一个诊断引入迁移。