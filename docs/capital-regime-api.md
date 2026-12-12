# 宏观资金环境读数接口（Capital Regime）

**本接口不构成投资建议。** 它只记录宏观资金环境的原始读数，不输出档位判定、评分、信号或任何配置动作。

## 用途

把「环境层 / 结构层 / 波动层」三层框架落成只读观测能力。三层各自回答一个问题：

| 层 | 字段值 | 观察对象 |
| --- | --- | --- |
| 环境层 | `env` | 利率与汇率：估值分位、中美利率、DR007、离岸人民币与 CNH 利率 |
| 结构层 | `struct` | 市场中长期位置：市值/GDP、估值分位、股债利差、ETF 份额、恒指趋势 |
| 波动层 | `vol` | 当日交易结构：广度、额价差、TRIN、量比、期权 PCR |

## 端点

```
GET /api/v1/capital-regime
```

### 请求参数

| 参数 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `date` | string | 否 | 目标日期 `YYYY-MM-DD`。默认取各指标最新可得读数 |
| `layers` | string | 否 | 逗号分隔的层过滤：`env` / `struct` / `vol`。默认三层全返回 |

非法 `layers` 或 `date` 返回 400，响应体形如：

```json
{"error": "invalid_layers", "message": "Unknown layer(s): bad. Allowed: env, struct, vol."}
```

### 响应结构

```json
{
  "as_of": "2026-12-11",
  "generated_at": "2026-12-12T01:10:01",
  "layers": {"env": [...], "struct": [...], "vol": [...]},
  "summaries": {"env": {...}, "struct": {...}, "vol": {...}},
  "notes": ["本接口仅记录宏观资金环境读数，不输出档位判定、评分或配置动作，不构成任何投资建议。"]
}
```

单个指标的字段：

| 字段 | 说明 |
| --- | --- |
| `id` | 指标编号，如 `E1` / `S1` / `V1` |
| `value` | 读数；不可得时为 `null` |
| `unit` | 单位 |
| `data_status` | 数据状态，见下 |
| `implementation_status` | 工程状态，见下 |
| `as_of` | 该读数对应的数据日期 |
| `source` | 数据来源 |
| `evidence` | 证据等级 A / B / C |
| `is_derived` | 是否为派生指标 |
| `source_family` | 指标族；同族指标共享输入与计算逻辑 |
| `formula` | 计算口径 |
| `detail` | 附加信息（双日期、锚类型、窗口长度、相位上下文等）；波动层另含 `market_phase` 与 `phase_status`（`ok` / `unavailable`） |
| `note` | 口径说明或待设计事项 |

### data_status（五态，互斥）

| 值 | 含义 |
| --- | --- |
| `ok` | 当日/当日最近可得数据正常 |
| `stale` | 数据可得但超出容忍窗口（如中美利差两侧日期相差超过 3 个自然日） |
| `missing` | 数据缺失，不填充、不外推 |
| `failed` | 数据源调用失败 |
| `not_applicable` | 当前情形下指标不适用（如 TRIN 分母为 0） |

### implementation_status（工程状态）

| 值 | 含义 |
| --- | --- |
| `implemented` | 模块内已接入并能出数 |
| `pending_design` | 公式或口径仍待设计，本期不出数 |
| `not_implemented` | 在范围内、算法已定，但本期尚未接入（缺接入路径，或数据源可用性未定） |

### 覆盖率双口径

`summaries.<layer>` 同时给出两组分子/分母：

- `coverage_manifest`：分母为该层全部指标数（含未实现项），衡量清单完成度。
- `coverage_effective`：分母为该层 `implemented` 指标数，衡量已接入部分的有效读数占比。

两者不可混称为「有效覆盖率」；`stale` 不计入分子。

`coverage_effective` 的分母按 `implementation_status == implemented` 计数，因此某个已接入指标本次取数失败（`data_status=failed`）不会把它移出分母——失败是当次运行的结果，不是工程进度。

波动层读数在相位上下文缺失时（`detail.phase_status=unavailable`）仍返回数值，但 `note` 会标注「描述性记录，不参与跨相位比较」，此时读数不可用于相位间对比。

结构层覆盖率的分母映射暂定：恒生指数是否计入结构层分母仍待确认（T7），当前按「计入」处理，不据此判断结构层是否达标。

## Web 界面

访问 `/capital-regime`（侧边栏「资金环境 / Funding」）。页面只做展示：三层分区、按层筛选、状态徽章、缺口显式标注，不提供汇总评分或操作建议。首次进入会请求全量快照，冷启动可能需要 30–75 秒。

## 当前指标状态

| ID | 指标 | 层 | 单位 | 状态 |
| --- | --- | --- | --- | --- |
| E1 | 沪深300 PE 历史分位 | env | % | implemented（窗口约 1 年，见 note） |
| E2 | 中国 10Y 国债 | env | % | implemented |
| E3 | 美国 10Y 国债 | env | % | implemented |
| E4 | 中美利差 | env | bp | implemented |
| E5 | DR007 | env | % | implemented（取 FDR007） |
| E6 | DR007 减政策利率 | env | bp | implemented（2026-11-02 起换锚，两段不拼接） |
| E7 | 1Y 同业存单利率 | env | % | not_implemented（无可用源） |
| E8 | OMO 净投放 | env | 亿元 | pending_design（时间归属待 T8） |
| E9 | USDCNH | env | 元 | implemented |
| E10 | CNH HIBOR 隔夜 | env | % | implemented（约 40 秒，按日缓存） |
| S1 | 全A总市值/GDP | struct | % | implemented |
| S2 | 全市场等权 PE 分位 | struct | % | pending_design（算法待 T4） |
| S3 | 股债利差 ERP | struct | % | pending_design |
| S4 | 汇金/中证金融持仓 | struct | 股/% | not_implemented（需自建季报解析） |
| S5 | IF 年化基差率 | struct | % | pending_design（现货口径待 T10） |
| S6 | 宽基 ETF 份额变化率 | struct | % | pending_design |
| S7 | 恒生指数趋势 | struct | 点位/无量纲 | implemented |
| V1 | 市场广度 | vol | % | implemented |
| V2 | 额价差 | vol | pp | implemented |
| V3 | TRIN | vol | 无量纲 | implemented |
| V4 | 量比 | vol | 倍 | pending_design（N 待定） |
| V5 | 期权 PCR | vol | 无量纲 | not_implemented（需期权链） |

合计 22 项：`implemented` 13、`pending_design` 6、`not_implemented` 3。

## 口径要点

- **E5**：取 `ak.repo_rate_hist` 的 `FDR007`（存款类机构 7 天回购），不是 `FR007`。
- **E4**：以中国交易日为锚，美方取前一可得值；两侧日期随结果返回（`detail.cn_as_of` / `detail.us_as_of`）。任一侧缺失时不单边计算。
- **E6**：2026-10-31 及以前用「DR007 − 7 天逆回购利率」，2026-11-02 起用「DR007 − 隔夜 1.25%」。两个锚类型分别标记，回测时必须分段统计，不得跨断点训练同一阈值或合并收益样本。
- **V1–V3**：先剔除停牌（成交额或价格为零），再计算；结果带 `market_phase` 与有效交易日。
- **V3**：上涨额、下跌额、下跌家数任一为 0 时返回 `not_applicable`。
- **S1**：市值取当日快照，GDP 取最近四个季度滚动值，两者时点不完全同步，已在 `note` 说明。

## 缓存与耗时

| 数据 | 缓存时长 | 典型耗时 |
| --- | --- | --- |
| 全市场快照 | 10 分钟 | 约 11 秒（新浪源） |
| CNH HIBOR | 12 小时 | 约 40 秒 |
| 沪深300 PE / 恒指日线 | 6 小时 | 数秒 |
| 中美利率 / DR007 | 3 小时 | 数秒 |
| USDCNH 报价 | 5 分钟 | 亚秒 |

首次冷启动约 60–75 秒，主要耗时在 HIBOR 与全市场快照；命中缓存后显著下降。指定 `layers` 时只抓该层需要的源，例如 `layers=vol` 仅需全市场快照，约 12 秒。

## 不在本接口范围内

- 档位判定、综合评分、加减仓建议、仓位建议
- 阈值设定与回测结论
- 历史序列的完整回溯（E9 只回答「能否当场取数」）

相关背景与设计决策见 `brain/briefs/2026-12-11-宏观资金追踪系统.md`。