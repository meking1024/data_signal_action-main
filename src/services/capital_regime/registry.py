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
        unit="%", formula="原始值", source="无可用数据源",
        evidence="C", source_family="cn_negotiable_cd",
        design_status=ImplementationStatus.NOT_IMPLEMENTED,
        note="ak.bond_china_yield 不含同业存单曲线，需另寻数据源。",
    ),
    MetricSpec(
        id="E8", layer=Layer.ENV, name="OMO 净投放", is_derived=True,
        unit="亿元", formula="投放_t - 到期_t（候选，不可直接实现）",
        source="央行公开市场业务公告列表", evidence="B",
        source_family="pbc_omo",
        design_status=ImplementationStatus.PENDING_DESIGN,
        note="时间归属口径待 T8：按操作日还是公告日、自然日还是交易日、是否只计隔夜。",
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
        note="香港离岸人民币隔夜利率；单日尖峰不可直接归因于央行干预。接口约 40 秒，按日缓存。",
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
        id="S2", layer=Layer.STRUCT, name="全市场等权 PE 分位", is_derived=False,
        unit="%", formula="等权算法待 T4",
        source="ak.stock_a_ttm_lyr", evidence="B",
        source_family="cn_market_valuation",
        design_status=ImplementationStatus.PENDING_DESIGN,
        note="数据源已含中位数/平均 PE 的现成分位字段，T4 只需选定字段口径，无需自算。",
    ),
    MetricSpec(
        id="S3", layer=Layer.STRUCT, name="股债利差 ERP", is_derived=True,
        unit="%", formula="100/PE加权 - E2（候选）",
        source="派生", evidence="B", source_family="cn_equity_bond_spread",
        design_status=ImplementationStatus.PENDING_DESIGN,
        note="PE 加权口径与 E2 取点规则待设计。",
    ),
    MetricSpec(
        id="S4", layer=Layer.STRUCT, name="汇金/中证金融持仓", is_derived=False,
        unit="股/%", formula="前十大股东持股数量环比变化",
        source="季报，需自建", evidence="C", source_family="sovereign_fund",
        design_status=ImplementationStatus.NOT_IMPLEMENTED,
        note="季报十大股东有披露滞后；市值变化不等于持股数量变化。当前无现成接口。",
    ),
    MetricSpec(
        id="S5", layer=Layer.STRUCT, name="IF 年化基差率", is_derived=True,
        unit="%", formula="(S - F)/S * 365/剩余自然日 * 100（候选，不可直接实现）",
        source="ak.futures_main_sina", evidence="B",
        source_family="if_basis",
        design_status=ImplementationStatus.PENDING_DESIGN,
        note="现货口径、换月规则、分红修正待 T10；当前无读数，勿以指标名称代替实际值。",
    ),
    MetricSpec(
        id="S6", layer=Layer.STRUCT, name="宽基 ETF 份额变化率", is_derived=True,
        unit="%", formula="Σ w_i * Δ份额_i / 份额_i（标准化与权重未定）",
        source="ak.fund_etf_fund_info_em", evidence="B",
        source_family="broad_etf_flow",
        design_status=ImplementationStatus.PENDING_DESIGN,
        note="ETF 池、权重与标准化方式未定。",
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
        id="V4", layer=Layer.VOL, name="量比", is_derived=True,
        unit="倍", formula="当日成交额 / 过去 N 日均额（N 待定）",
        source="全市场快照 + 历史成交额", evidence="B",
        source_family="cn_turnover_ratio",
        design_status=ImplementationStatus.PENDING_DESIGN,
        note="N 未定（T2），本期不出数；勿以名称代替实际读数。",
    ),
    MetricSpec(
        id="V5", layer=Layer.VOL, name="期权 PCR", is_derived=False,
        unit="无量纲", formula="认沽 / 认购（量或仓，口径须单一）",
        source="50/300/500 期权链，需自建", evidence="C",
        source_family="option_pcr",
        design_status=ImplementationStatus.NOT_IMPLEMENTED,
        note="需期权链数据，量/仓口径未定。",
    ),
)

SPECS_BY_ID: dict[str, MetricSpec] = {spec.id: spec for spec in METRIC_SPECS}

LAYER_ORDER: tuple[Layer, ...] = (Layer.ENV, Layer.STRUCT, Layer.VOL)


def specs_for_layer(layer: Layer) -> list[MetricSpec]:
    return [spec for spec in METRIC_SPECS if spec.layer is layer]


def spec_by_id_or_none(metric_id: str) -> MetricSpec | None:
    return SPECS_BY_ID.get(metric_id)
