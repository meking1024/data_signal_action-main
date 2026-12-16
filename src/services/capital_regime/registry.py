# -*- coding: utf-8 -*-
"""Static registry of the 22 observation metrics.

Every entry mirrors the brief (section 4.2). The registry holds *design*
metadata only; whether a metric can actually produce a number is decided at
runtime by the presence of a handler in ``service.py``.

``source_family`` groups metrics that share the same input data and the same
calculation path (per brief 5.3). Only metrics inside the same family are
treated as one evidence line; two metrics are never merged merely because
their source URL looks similar.
"""

from __future__ import annotations

from dataclasses import dataclass

from src.services.capital_regime.models import ImplementationStatus, Layer


@dataclass(frozen=True)
class MetricSpec:
    id: str
    layer: Layer
    name: str
    is_derived: bool
    unit: str
    formula: str
    source: str
    evidence: str
    source_family: str
    design_status: ImplementationStatus
    note: str | None = None


METRIC_SPECS: tuple[MetricSpec, ...] = (
    # ---------------- environment layer ----------------
    MetricSpec(
        id="E1", layer=Layer.ENV, name="沪深300 PE 历史分位", is_derived=False,
        unit="%",
        formula="rank(PE_TTM_t)/(N-1)*100",
        source="ak.stock_index_pe_lg(symbol='沪深300')",
        evidence="B", source_family="cn_index_valuation",
        design_status=ImplementationStatus.IMPLEMENTED,
        note="源仅约一年日频，5 年主窗口不可得；先看 window_days 确认实际窗口，再读分位。",
    ),
    MetricSpec(
        id="E2", layer=Layer.ENV, name="中国 10Y 国债收益率", is_derived=False,
        unit="%", formula="原始值",
        source="ak.bond_zh_us_rate", evidence="B", source_family="cn_govt_bond",
        design_status=ImplementationStatus.IMPLEMENTED,
        note="方向判读所需均线窗口待 T2 确认，本期只输出原始值。",
    ),
    MetricSpec(
        id="E3", layer=Layer.ENV, name="美国 10Y 国债收益率", is_derived=False,
        unit="%", formula="原始值",
        source="ak.bond_zh_us_rate", evidence="B", source_family="us_govt_bond",
        design_status=ImplementationStatus.IMPLEMENTED,
        note="方向判读所需均线窗口待 T2 确认，本期只输出原始值。",
    ),
    MetricSpec(
        id="E4", layer=Layer.ENV, name="中美利差", is_derived=True,
        unit="bp", formula="(E2(T) - E3(T-1)) * 100",
        source="派生", evidence="B", source_family="cn_us_spread",
        design_status=ImplementationStatus.IMPLEMENTED,
        note="以中国交易日为锚，美方取前一可得值；两侧日期均随结果返回。",
    ),
    MetricSpec(
        id="E5", layer=Layer.ENV, name="DR007", is_derived=False,
        unit="%", formula="原始值（取 FDR007 列）",
        source="ak.repo_rate_hist()['FDR007']", evidence="A",
        source_family="cn_interbank",
        design_status=ImplementationStatus.IMPLEMENTED,
        note="取 FDR007（存款类机构 7 天回购），不是 FR007，两者不可混用。",
    ),
    MetricSpec(
        id="E6", layer=Layer.ENV, name="DR007 减政策利率", is_derived=True,
        unit="bp", formula="(E5 - policy_rate_t) * 100，分段",
        source="派生 + 政策利率分段配置", evidence="B",
        source_family="cn_interbank",
        design_status=ImplementationStatus.IMPLEMENTED,
        note="看 anchor_type：2026-11-02 起锚由 7 天改为隔夜，断点两侧不可直接比较，也不可合并回测。",
    ),
    MetricSpec(
        id="E7", layer=Layer.ENV, name="1Y 同业存单利率", is_derived=False,
        unit="%", formula="原始值（同业存单 AAA 曲线 1Y 节点）",
        source="中国货币网 债券收盘收益率曲线-同业存单(AAA)，经 ak.bond_china_close_return",
        evidence="B", source_family="cn_negotiable_cd",
        design_status=ImplementationStatus.IMPLEMENTED,
        note="口径：AAA 级同业存单到期收益率曲线 1Y 节点，日频、T 日盘后出数。个别交易日无 1Y 节点（曲线止于 11M），此时取 1 年内最长节点并在 note/detail.term_years 标注，不冒充 1Y。",
    ),
    MetricSpec(
        id="E8", layer=Layer.ENV, name="OMO 净投放", is_derived=True,
        unit="亿元", formula="投放_t - 到期_t（投标按央行公告中标量）",
        source="央行公开市场业务交易公告（zhengcehuobisi/.../125475 列表 + 单篇正文）", evidence="B",
        source_family="pbc_omo",
        design_status=ImplementationStatus.IMPLEMENTED,
        note="口径（2026-12-16 用户确认）：按操作日归属；只计公开市场逆回购（隔夜与 7 天等期限），不含 MLF、买断式逆回购、国库现金定存、央票互换；到期按期限自然日累加，隔夜到期为下一个交易日、期限腿落在非交易日顺延。投放取公告表中的中标量而非投标量。",
    ),
    MetricSpec(
        id="E9", layer=Layer.ENV, name="USDCNH 离岸人民币", is_derived=False,
        unit="元", formula="原始值",
        source="新浪 hq.sinajs.cn fx_susdcnh（需 Referer）", evidence="A",
        source_family="cnh_spot",
        design_status=ImplementationStatus.IMPLEMENTED,
        note="实时快照，尚无历史序列；只回答能否当场取数，序列可行性归 T9。",
    ),
    MetricSpec(
        id="E10", layer=Layer.ENV, name="CNH HIBOR（隔夜）", is_derived=False,
        unit="%", formula="原始值",
        source="ak.rate_interbank(香港银行同业拆借市场/Hibor人民币/隔夜)",
        evidence="A", source_family="hk_hibor",
        design_status=ImplementationStatus.IMPLEMENTED,
        note="香港离岸人民币隔夜利率；单日尖峰不可直接归因于央行干预。取东财拆借利率表最新一页（约 4 秒，失败回退 akshare 全量翻页），结果按日缓存。",
    ),
    # ---------------- structure layer ----------------
    MetricSpec(
        id="S1", layer=Layer.STRUCT, name="全A总市值/GDP", is_derived=True,
        unit="%", formula="全A总市值 / 滚动4季GDP * 100",
        source="全市场快照 total_mv 汇总 + ak.macro_china_gdp", evidence="B",
        source_family="cn_market_cap",
        design_status=ImplementationStatus.IMPLEMENTED,
        note="分子当日市值、分母最近四季 GDP，时点不同步；看长期位置，不作精确估值或短期择时。",
    ),
    MetricSpec(
        id="S2", layer=Layer.STRUCT, name="全市场 PE 分位（中位数，估值代理）", is_derived=False,
        unit="%", formula="rank(middlePETTM_t)/(N-1)*100，N=60 个月",
        source="ak.stock_a_ttm_lyr（月频）", evidence="B",
        source_family="cn_market_valuation",
        design_status=ImplementationStatus.IMPLEMENTED,
        note="口径：中位数 PE（middlePETTM）作为全市场估值代理，5 年（60 个月）滚动窗口，10 年作对照；源为月频，窗口按月计。不是加权整体法 PE。",
    ),
    MetricSpec(
        id="S3", layer=Layer.STRUCT, name="股债利差 ERP（估值代理）", is_derived=True,
        unit="pp", formula="100/PE中位数 - 10Y国债收益率",
        source="派生（S2 + E2）", evidence="B", source_family="cn_equity_bond_spread",
        design_status=ImplementationStatus.IMPLEMENTED,
        note="口径：中位数 PE 的倒数减 10Y 国债收益率，是估值代理而非加权盈利收益率 ERP；PE 与 S2 同（月频），国债取最近可得交易日，两侧日期不同步不做插值，detail 分列日期。",
    ),
    MetricSpec(
        id="S4", layer=Layer.STRUCT, name="汇金/中证金融持仓", is_derived=False,
        unit="%", formula="(Σ持股数_t / Σ持股数_t-1 - 1) * 100，t 为报告期",
        source="东财个股十大股东（ak.stock_gdfx_top_10_em），按季度报告期取数",
        evidence="B", source_family="sovereign_fund",
        design_status=ImplementationStatus.IMPLEMENTED,
        note="口径：中央汇金投资 + 中央汇金资管 + 中国证券金融三家在样本篮子（工/建/农/中四大行）的持股数量合计环比。季频、滞后约一季（T 日看到的是上一报告期）；样本篮子不代表汇金全部持仓，ETF 与券商持股未覆盖；持股数量变化不含市值波动。",
    ),
    MetricSpec(
        id="S5", layer=Layer.STRUCT, name="IF 年化基差率（主力合约）", is_derived=True,
        unit="%", formula="(F - S)/S * 365/剩余自然日 * 100",
        source="ak.match_main_contract(cffex) + ak.futures_zh_daily_sina(具体合约) / 兜底 ak.futures_main_sina(IF0)", evidence="B",
        source_family="if_basis",
        design_status=ImplementationStatus.IMPLEMENTED,
        note="口径：优先取当前主力具体合约（如 IF2612）及其真实交割日（第三个周五），对沪深 300 收盘，年化 365 自然日；只能拿到连续 IF0 时按行情月推算到期日并标 expiry_is_approx=true，换月附近读数不可当精确值。",
    ),
    MetricSpec(
        id="S6", layer=Layer.STRUCT, name="宽基 ETF 份额变化率", is_derived=True,
        unit="%", formula="(Σ份额_t / Σ份额_t-1 - 1) * 100",
        source="上交所 ETF 基金份额（query.sse.com.cn，COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L）",
        evidence="B", source_family="broad_etf_flow",
        design_status=ImplementationStatus.IMPLEMENTED,
        note="口径：沪市 4 只宽基（510050 上证50 / 510300 沪深300 / 510500 中证500 / 588000 科创50）合计份额环比，按份额加权（非等权），日频。交易所披露滞后一个交易日；深市份额接口只给最新快照、无法算环比，故未纳入，读数偏沪市。",
    ),
    MetricSpec(
        id="S7", layer=Layer.STRUCT, name="恒生指数趋势", is_derived=False,
        unit="点位/无量纲", formula="MA20 与 MA60 关系 + 60 日高低位置",
        source="ak.stock_hk_index_daily_sina(symbol='HSI')", evidence="B",
        source_family="hsi_trend",
        design_status=ImplementationStatus.IMPLEMENTED,
        note="外部风险偏好的验证项；与 A 股领先关系不固定，不作单独预测信号。",
    ),
    # ---------------- volatility layer ----------------
    MetricSpec(
        id="V1", layer=Layer.VOL, name="市场广度", is_derived=False,
        unit="%", formula="上涨家数 / 全部交易家数 * 100（剔停牌）",
        source="全市场快照", evidence="B", source_family="cn_breadth_amount",
        design_status=ImplementationStatus.IMPLEMENTED,
        note="不计个股权重与涨幅大小；广度不等于涨跌幅。",
    ),
    MetricSpec(
        id="V2", layer=Layer.VOL, name="额价差", is_derived=True,
        unit="pp",
        formula="(上涨成交额/总成交额 - 上涨家数/交易家数) * 100",
        source="全市场快照", evidence="B", source_family="cn_breadth_amount",
        design_status=ImplementationStatus.IMPLEMENTED,
        note="与 V3 共用涨跌家数和成交额输入，同属一个证据族，不可当两份独立证据。",
    ),
    MetricSpec(
        id="V3", layer=Layer.VOL, name="TRIN", is_derived=True,
        unit="无量纲", formula="(上涨家数/下跌家数) / (上涨额/下跌额)",
        source="全市场快照", evidence="B", source_family="cn_breadth_amount",
        design_status=ImplementationStatus.IMPLEMENTED,
        note="描述成交结构，不是方向保证；单侧为零时归为 not_applicable。",
    ),
    MetricSpec(
        id="V4", layer=Layer.VOL, name="量比（上证综指成交额代理）", is_derived=True,
        unit="倍", formula="当日成交额 / 前 5 个交易日均额",
        source="ak.stock_zh_index_daily_tx(sh000001)", evidence="B",
        source_family="cn_turnover_ratio",
        design_status=ImplementationStatus.IMPLEMENTED,
        note="口径：5 日窗口（与个股 volume_ratio 一致）；分子分母都取上证综指成交额，只是全市场活跃度的代理，不是全市场成交额本身；只读比值，不用绝对金额。",
    ),
    MetricSpec(
        id="V5", layer=Layer.VOL, name="期权 PCR", is_derived=False,
        unit="无量纲", formula="认沽成交量 / 认购成交量（成交口径，单一）",
        source="上交所期权每日统计（ak.option_daily_stats_sse，沪市 510050/510300/510500 合计）", evidence="B",
        source_family="option_pcr",
        design_status=ImplementationStatus.IMPLEMENTED,
        note="口径（2026-12-16）：沪市 50/300/500ETF 期权合计认沽成交量 ÷ 合计认购成交量，成交口径；>1 表示认沽成交多于认购。持仓 PCR 只在 detail 里作参考，不参与主读数。深市合约与科创 50 期权未纳入，读数偏沪市。",
    ),
)

SPECS_BY_ID: dict[str, MetricSpec] = {spec.id: spec for spec in METRIC_SPECS}

LAYER_ORDER: tuple[Layer, ...] = (Layer.ENV, Layer.STRUCT, Layer.VOL)


def specs_for_layer(layer: Layer) -> list[MetricSpec]:
    return [spec for spec in METRIC_SPECS if spec.layer is layer]


def spec_by_id_or_none(metric_id: str) -> MetricSpec | None:
    return SPECS_BY_ID.get(metric_id)
