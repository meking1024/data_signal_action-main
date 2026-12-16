# 日线复权口径统一与来源验证（2026-12-13）

> 目标口径：**前复权（qfq）** 作为 `stock_daily` 唯一入库口径。
> 方法：同一标的、同一区间逐源调用项目真实链路 `BaseFetcher.get_daily_data()`，以收盘价比值判断口径是否一致。
> 标注：✅ 实测可复核｜◐ 代码事实未实跑｜⚠️ 已知语义差异

## 一、验证方法

对 600519、2026-05-01 ~ 2026-12-12（151 个交易日，跨越 2026-06-26 除权日）逐源取数，计算 `ratio = close_src / close_base`：

- ratio 恒为 1（±0.3%）：口径一致，可直接混表；
- ratio 分段恒定、段间跳变：复权因子差异（qfq vs 不复权），可按段换算；
- ratio 无规律抖动：口径不一致或数据错位，禁止混表。

工具：`scripts/verify-adjust-mode-sources.py`（只读，不写库）。

## 二、前复权本身是否生效

新浪同源双口径对照（`ak.stock_zh_a_daily` 的 `adjust="qfq"` 与 `adjust=""`）：

- `qfq / 不复权` 比值范围 `0.976876 ~ 1.000000`，全段只有 9 个不同取值；
- 唯一一次跳变在 **2026-06-26**，跳幅 2.37%（`0.9769 → 1.0000`）。

结论：该日即除权日，前复权链路真实生效，复权因子约 `0.9769`。这也给出判定基准——任何源若"看不到"这一跳变，就说明它给的是不复权价。

## 三、各源实测结果（A 股 600519，151 个交易日）

| 源 | 代码口径 | 末日收盘 | ratio 中位数 | 判定 |
|---|---|---|---|---|
| AkshareFetcher | `adjust="qfq"` | 1542.000 | 1.000000 | 基准 |
| HithinkFinanceFetcher | `adjust="forward"` | 1542.000 | 1.000000 | 与基准逐日一致 ✅ |
| TencentFetcher | `qfq` | 1542.000 | 1.000000 | 与基准逐日一致 ✅ |
| BaostockFetcher | `adjustflag="2"` | 1542.000 | 1.000000 | 一致，但除权前段最大差 0.28% ⚠️ |
| EfinanceFetcher | `fqt=1` | — | — | 本次东财接口断连未取到（环境问题，非口径问题） |
| HithinkDuckDbFetcher | `v_daily_qfq` | — | — | 判陈旧抛错（本地库最新 2026-11-20） |

四源对齐 151 天，日间极差中位数 `0.0000%`、最大 `0.2795%`、超 0.3% 天数 `0/151`。

**已知偏差**：Baostock 在 2026-05-06 ~ 05-12（除权日之前）系统性偏低约 0.25–0.28%，其余日期与三家一致。属复权因子精度差异，不是口径错误；与其它源混表时会在除权日前后留下 0.3% 量级的断点，小于除权跳空（2.37%），但会影响精确回测。

## 四、全源能力矩阵

| 源 | 改前状态 | 现状 | 依据 |
|---|---|---|---|
| akshare（东财/新浪/腾讯） | qfq | 不变 | `adjust="qfq"` ✅ |
| efinance | qfq | 不变 | `fqt=1` ◐ |
| baostock | qfq | 不变 | `adjustflag="2"` ✅ |
| hithink_finance | qfq | 不变 | `adjust="forward"` ✅ |
| hithink_duckdb | qfq | 不变（需增量同步） | 视图 `v_daily_qfq` ✅ |
| longbridge（日线） | qfq | 不变 | `AdjustType.ForwardAdjust`（`:892`）◐ |
| **tickflow** | 默认 `none` | **改默认 `forward`**，非法配置回落 forward | ◐ 无 Key 未实跑 |
| **tickplus** | 默认 `none`，管理器未传参 | **默认 `forward`，管理器显式传 `forward`** | ◐ 无 Key 未实跑 |
| **futu** | `autype=AuType.NONE`（不复权） | **`autype=AuType.QFQ`** | ◐ 无 OpenD 未实跑 |
| tushare | `daily()` 不复权 | 未改造，`adjust_mode` 记 `none` | ⚠️ 启用前须改 `pro_bar(adj='qfq')` |
| pytdx | `get_security_bars` 原始价 | 未改造，`adjust_mode` 记 `none` | ⚠️ 无复权能力，需自算因子或停用 |
| miaoxiang | 未核实 | `adjust_mode` 写 NULL | ❓ 待核 |
| yfinance | `auto_adjust=True` | 不变，单独标 `auto_adjust` | ⚠️ 含分红再投，语义≠境内 qfq |

## 五、一致性与后续约束

1. `adjust_mode` 登记表已按上表更新，写入库的每一行都能追溯口径。
2. 混表检测口径：同一 `code` 连续区间内 `adjust_mode` 不一致，即视为跨源接缝，回测需按段校验。
3. tickflow / tickplus 的合法取值是 `none|forward|backward`，不是 `qfq`；代码内统一用 `forward` 表达前复权。
4. 前复权会随最新一次除权整体漂移，历史行数值不稳定。若后续要求回测严格可复现，需改为"存原始价 + 复权因子"，届时 `adjust_mode` 字段可承载该切换。