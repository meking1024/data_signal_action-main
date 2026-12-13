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

看数值前先确认口径。以下为各项的关键提醒，与接口返回的 `note` 一致。

**环境层**

- **E1**：当前源仅约一年日频，5 年主窗口不可得。先看 `detail.window_days` 确认实际窗口，再看分位；`window_sufficient=false` 时分位仅供短期参考。
- **E2 / E3**：只输出原始收益率，均线窗口与趋势判读待 T2，未定之前不做方向结论。
- **E4**：以中国交易日为锚，美方取前一可得值；两侧日期随结果返回（`detail.cn_as_of` / `detail.us_as_of`）。任一侧缺失时不单边计算。
- **E5**：取 `ak.repo_rate_hist` 的 `FDR007`（存款类机构 7 天回购），不是 `FR007`，两者不可混用。
- **E6**：看 `detail.anchor_type`。2026-10-31 及以前用「DR007 − 7 天逆回购利率」，2026-11-02 起用「DR007 − 隔夜 1.25%」。两个锚类型分别标记，断点两侧不可直接比较，回测必须分段统计，不得跨断点训练同一阈值或合并收益样本。
- **E7**：未接入。`ak.bond_china_yield` 不含同业存单曲线，需另寻数据源。
- **E8**：口径待设计（T8）——按操作日还是公告日归属、自然日还是交易日匹配到期、是否只计隔夜。当前无正式公式。
- **E9**：新浪实时快照，尚无历史序列；只回答「能否当场取数」，序列可行性归 T9。
- **E10**：香港离岸人民币隔夜利率。单日尖峰不可直接归因于央行干预；接口约 40 秒，按日缓存。

**结构层**

- **S1**：分子当日市值、分母最近四季 GDP，时点不同步。看长期位置，不作精确估值或短期择时依据。
- **S2**：数据源已含现成分位字段，T4 只需选定字段口径。
- **S4**：季报十大股东有披露滞后；市值变化不等于持股数量变化。当前无现成接口。
- **S5 / S6**：算法未定（T10 / 归一化方式），当前无读数，不能拿指标名称代替实际值。
- **S7**：外部风险偏好的验证项；与 A 股领先关系不固定，不作单独预测信号。

**波动层**

- **V1–V3**：先剔除停牌（成交额或价格为零），再计算；结果带 `market_phase` 与有效交易日。
- **V1**：不计个股权重与涨幅大小，广度不等于涨跌幅。
- **V2 / V3**：共用涨跌家数和成交额输入，同属一个证据族（`source_family=cn_breadth_amount`），不可当两份独立证据。
- **V3**：描述成交结构，不是方向保证；上涨额、下跌额、下跌家数任一为 0 时返回 `not_applicable`。
- **V4 / V5**：未实现。周期、标的与成交量/持仓量口径均需先确定。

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