# 停复牌显式状态（D10 第一步）

> 2026-12-14 落地｜对应简报《2026-12-12-数据源缺口与口径统一》D10 方案①
> 范围：只做「状态 + 诊断字段」，**不改买卖逻辑、不跳过停牌股、不定复牌规则**。

## 为什么要有这个字段

之前全仓库没有停牌日历，只有「行情缺价即跳过」的隐式过滤（`akshare_fetcher.py` / `efinance_fetcher.py` / `tushare_fetcher.py`）。
后果是无法区分四种情况：全天停牌、临时停牌、当日无成交、行情数据缺失。报告里看不出差异，回测统计也解释不了「为什么这只票没后续 bar」。

现在每次分析都会在 `report.meta.trading_status` 里给出一个显式状态。

## 字段结构

`POST /api/v1/analysis/analyze` 的响应、以及历史记录里的报告载荷，`report.meta` 新增可选字段：

```json
"trading_status": {
  "status": "active",
  "as_of": "2026-12-11",
  "source": "akshare.stock_tfp_em",
  "suspension": null,
  "note": "未在交易所停牌清单中命中当日区间"
}
```

命中停牌时：

```json
"trading_status": {
  "status": "suspended",
  "as_of": "2026-12-14",
  "source": "akshare.stock_tfp_em",
  "suspension": {
    "type": "连续停牌",
    "reason": "拟筹划重大资产重组",
    "start": "2026-12-11",
    "end": "2026-12-24",
    "expected_resume": "2026-12-25"
  },
  "note": "命中交易所停牌事件区间：行情可能缺价，结论不代表当日可成交"
}
```

| `status` | 含义 | 能不能当「有成交」用 |
|---|---|---|
| `active` | 清单可用，且当日不在停牌区间内 | 是 |
| `suspended` | 当日落在交易所停牌事件区间内 | **否**，报告结论不代表可成交 |
| `unknown` | 清单取不到（网络/接口异常）或查询被关闭 | 不知道，不要假设 |
| `not_applicable` | 非 A 股（港股/美股/指数） | 不适用 |

## 口径要点

- **数据源**：`akshare.stock_tfp_em(date=YYYYMMDD)`，东方财富停牌事件清单。
- **它是事件清单，不是当日名单**。`停牌时间` 可能在**未来**（如 12-15 起停），`停牌截止时间` 可能为空（截止日未定）。因此判定必须按区间：`start <= as_of` 且（`end` 为空或 `as_of <= end`）。只看「代码在清单里」会误判。
- `suspension.type` 直接取接口的「停牌期限」字段（`停牌一天` / `连续停牌` 等），不做二次归并。
- `end` 为空不表示「永不复牌」，只表示接口没给截止日；复牌以 `expected_resume` 或后续清单变化为准。

## 缓存与开关

- 按日文件缓存：`data/cache/suspension/YYYY-MM-DD.json`（`data/` 已在 `.gitignore`）。成功才写，失败不写——「取不到清单」绝不能当成「没有停牌」。
- 进程内缓存同上，避免并发分析对同一日期重复打接口。
- `TRADING_STATUS_LOOKUP=0` 关闭查询，返回 `unknown` 并说明原因。测试默认关闭（`tests/conftest.py`）。

## 当前不覆盖的部分

1. **「无成交」与「数据缺失」仍需行情层判定**：清单说没停牌、但当日没有 bar ⇒ 疑似无成交；清单取不到且没有 bar ⇒ 数据缺失。
2. **复牌规则未定**：复牌首日无涨跌幅限制、停牌期间指标（均线/量比）如何跨期，等状态字段稳定后再定。
3. **回测未使用该状态**：回测仍按「有没有 bar」走；后续可用该字段把 `insufficient_data` 细分为「停牌无 bar」与「源缺失」。
4. **前端未展示**：字段已进 API 与持久化载荷，Web 报告页尚未渲染。

## 验证

```bash
# 单元测试（不打网络）
/Users/macyang/envlib/anconda3/anaconda3/envs/dsa-arm/bin/python -m pytest tests/test_trading_status_service.py -q

# 真实接口抽查（2026-12-14 实测）
# 000972 2026-12-11 → suspended（停牌一天）
# 301611 2026-12-11 → suspended（连续停牌至 12-24）
# 603359 2026-12-11 → active（12-15 才停，属未来事件）
# 600519 2026-12-11 → active
```