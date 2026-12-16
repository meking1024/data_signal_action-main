import type {
  CapitalRegimeLayer,
  CapitalRegimeLayerSummary,
  CapitalRegimeMetric,
} from '../../types/capitalRegime';

/**
 * 三层总览的白名单：每层取哪几项进摘要。
 * 取舍理由见 brain/briefs/2026-12-15-资金环境页面三层总结.md §5.2。
 */
export const SUMMARY_IDS: Record<CapitalRegimeLayer, string[]> = {
  env: ['E5', 'E6', 'E4', 'E1'],
  struct: ['S1', 'S2', 'S3', 'S5'],
  vol: ['V1', 'V2', 'V4'],
};

export interface InterpPart {
  key: string;
  params?: Record<string, string | number>;
  /** 窗口不足 5 年/60 个月时，组件追加「仅供参考」提示 */
  shortWindow?: boolean;
}

const LAYER_ORDER: CapitalRegimeLayer[] = ['env', 'struct', 'vol'];

function num(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

function detailNum(metric: CapitalRegimeMetric, key: string): number | null {
  return num(metric.detail[key]);
}

function detailStr(metric: CapitalRegimeMetric, key: string): string | null {
  const value = metric.detail[key];
  return typeof value === 'string' && value.length > 0 ? value : null;
}

/** 固定小数位，缺值给 -- */
function fixed(value: number | null, digits: number): string {
  return value === null ? '--' : value.toFixed(digits);
}

/** 固定小数位并去掉尾随 0（1.501 → 1.501，4.86 → 4.86） */
function trim(value: number | null, digits: number): string {
  if (value === null) return '--';
  return value.toFixed(digits).replace(/0+$/, '').replace(/\.$/, '');
}

type Builder = (metric: CapitalRegimeMetric) => InterpPart | null;

const BUILDERS: Record<string, Builder> = {
  E1: (metric) => {
    const percentile = num(metric.value);
    if (percentile === null) return null;
    return {
      key: 'capitalRegime.interp.E1',
      params: {
        pe: fixed(detailNum(metric, 'pe_ttm'), 2),
        window: String(Math.round(detailNum(metric, 'window_days') ?? 0)),
        pct: fixed(percentile, 1),
      },
      shortWindow: metric.detail['window_sufficient'] === false,
    };
  },
  E2: (metric) => {
    const value = num(metric.value);
    if (value === null) return null;
    return { key: 'capitalRegime.interp.E2', params: { v: trim(value, 3) } };
  },
  E3: (metric) => {
    const value = num(metric.value);
    if (value === null) return null;
    return {
      key: 'capitalRegime.interp.E3',
      params: { v: trim(value, 3), asOf: metric.asOf ?? '--' },
    };
  },
  E4: (metric) => {
    const value = num(metric.value);
    if (value === null) return null;
    return {
      key: 'capitalRegime.interp.E4',
      params: {
        v: String(Math.round(value)),
        direction: value < 0 ? 'capitalRegime.interp.E4.inverted' : 'capitalRegime.interp.E4.positive',
      },
    };
  },
  E5: (metric) => {
    const value = num(metric.value);
    if (value === null) return null;
    return { key: 'capitalRegime.interp.E5', params: { v: trim(value, 3) } };
  },
  E6: (metric): InterpPart | null => {
    const value = num(metric.value);
    if (value === null) return null;
    const anchor = detailStr(metric, 'anchor_instrument');
    const anchorRate = detailNum(metric, 'anchor_rate_pct');
    const direction = value >= 0 ? 'capitalRegime.interp.E6.higher' : 'capitalRegime.interp.E6.lower';
    const abs = String(Math.abs(Math.round(value)));
    if (anchor && anchorRate !== null) {
      return {
        key: 'capitalRegime.interp.E6',
        params: { anchor, rate: trim(anchorRate, 2), direction, abs },
      };
    }
    return { key: 'capitalRegime.interp.E6.plain', params: { direction, abs } };
  },
  E9: (metric) => {
    const value = num(metric.value);
    if (value === null) return null;
    return { key: 'capitalRegime.interp.E9', params: { v: fixed(value, 4) } };
  },
  E10: (metric) => {
    const value = num(metric.value);
    if (value === null) return null;
    return {
      key: 'capitalRegime.interp.E10',
      params: { v: fixed(value, 4), asOf: metric.asOf ?? '--' },
    };
  },
  S1: (metric) => {
    const value = num(metric.value);
    if (value === null) return null;
    return { key: 'capitalRegime.interp.S1', params: { v: fixed(value, 1) } };
  },
  S2: (metric) => {
    const percentile = num(metric.value);
    if (percentile === null) return null;
    return {
      key: 'capitalRegime.interp.S2',
      params: {
        pe: fixed(detailNum(metric, 'middle_pe'), 2),
        months: String(Math.round(detailNum(metric, 'window_months') ?? 0)),
        pct: fixed(percentile, 1),
      },
      shortWindow: metric.detail['window_sufficient'] === false,
    };
  },
  S3: (metric) => {
    const value = num(metric.value);
    if (value === null) return null;
    return { key: 'capitalRegime.interp.S3', params: { v: fixed(value, 2) } };
  },
  S5: (metric) => {
    const annual = num(metric.value);
    const basis = detailNum(metric, 'basis_pct');
    if (annual === null || basis === null) return null;
    return {
      key: 'capitalRegime.interp.S5',
      params: {
        kind: basis < 0 ? 'capitalRegime.interp.S5.discount' : 'capitalRegime.interp.S5.premium',
        basis: fixed(Math.abs(basis), 2),
        annual: fixed(Math.abs(annual), 2),
        days: String(Math.round(detailNum(metric, 'days_to_expiry') ?? 0)),
      },
    };
  },
  S7: (metric) => {
    const close = num(metric.value);
    if (close === null) return null;
    const maRelation = detailStr(metric, 'ma20_vs_ma60');
    const closeRelation = detailStr(metric, 'close_vs_ma60');
    let state = 'capitalRegime.interp.S7.mixed';
    if (maRelation === 'below' && closeRelation === 'below') state = 'capitalRegime.interp.S7.below';
    else if (maRelation === 'above' && closeRelation === 'above') state = 'capitalRegime.interp.S7.above';
    return {
      key: 'capitalRegime.interp.S7',
      params: {
        close: fixed(close, 2),
        state,
        pos: fixed(detailNum(metric, 'pos_in_60d_range'), 1),
      },
    };
  },
  V1: (metric) => {
    const breadth = num(metric.value);
    if (breadth === null) return null;
    return {
      key: 'capitalRegime.interp.V1',
      params: {
        up: String(Math.round(detailNum(metric, 'up_count') ?? 0)),
        down: String(Math.round(detailNum(metric, 'down_count') ?? 0)),
        v: fixed(breadth, 1),
      },
    };
  },
  V2: (metric) => {
    const value = num(metric.value);
    if (value === null) return null;
    return {
      key: 'capitalRegime.interp.V2',
      params: {
        direction: value >= 0 ? 'capitalRegime.interp.V2.higher' : 'capitalRegime.interp.V2.lower',
        abs: fixed(Math.abs(value), 1),
      },
    };
  },
  V3: (metric) => {
    const value = num(metric.value);
    if (value === null) return null;
    return {
      key: 'capitalRegime.interp.V3',
      params: {
        v: fixed(value, 4),
        side: value < 1 ? 'capitalRegime.interp.V3.below' : 'capitalRegime.interp.V3.above',
      },
    };
  },
  V4: (metric) => {
    const value = num(metric.value);
    if (value === null) return null;
    let kind = 'capitalRegime.interp.V4.flat';
    if (value <= 0.98) kind = 'capitalRegime.interp.V4.shrink';
    else if (value >= 1.02) kind = 'capitalRegime.interp.V4.expand';
    return {
      key: 'capitalRegime.interp.V4',
      params: { v: fixed(value, 2), kind },
    };
  },
};

/** 单指标 L2 解读（事实 + 描述性措辞，每句都能指回读数与参照物） */
export function interpretMetric(metric: CapitalRegimeMetric): InterpPart | null {
  const builder = BUILDERS[metric.id];
  if (!builder) return null;
  return builder(metric);
}

/** 按白名单取摘要指标，顺序即展示顺序 */
export function summaryMetrics(
  layer: CapitalRegimeLayer,
  metrics: CapitalRegimeMetric[],
): CapitalRegimeMetric[] {
  const byId = new Map(metrics.map((metric) => [metric.id, metric]));
  return SUMMARY_IDS[layer]
    .map((id) => byId.get(id))
    .filter((metric): metric is CapitalRegimeMetric => Boolean(metric));
}

/** 缺口：取不到数或还没实现，逐个列出，不隐藏 */
export function gapMetrics(metrics: CapitalRegimeMetric[]): CapitalRegimeMetric[] {
  return metrics.filter(
    (metric) => metric.dataStatus === 'missing' || metric.implementationStatus !== 'implemented',
  );
}

/** 波动层盘面相位（postmarket / intraday / premarket） */
export function pickMarketPhase(metrics: CapitalRegimeMetric[]): string | null {
  for (const metric of metrics) {
    const phase = detailStr(metric, 'market_phase');
    if (phase) return phase;
  }
  return null;
}

export interface OverviewSignal {
  key: string;
  params: Record<string, string | number>;
}

/** 口径分歧提示：只描述事实，不做方向判断 */
export function buildSignals(
  snapshotLayers: Record<CapitalRegimeLayer, CapitalRegimeMetric[]>,
  summaries: Record<CapitalRegimeLayer, CapitalRegimeLayerSummary>,
  layerLabel: (layer: CapitalRegimeLayer) => string,
): OverviewSignal[] {
  const all = [...snapshotLayers.env, ...snapshotLayers.struct, ...snapshotLayers.vol];
  const valueOf = (id: string): number | null => {
    const metric = all.find((item) => item.id === id);
    return metric ? num(metric.value) : null;
  };

  const signals: OverviewSignal[] = [];
  const s1 = valueOf('S1');
  const s2 = valueOf('S2');
  if (s1 !== null && s2 !== null && s1 >= 70 && s2 <= 40) {
    signals.push({
      key: 'capitalRegime.overview.signal.scaleSplit',
      params: { a: fixed(s1, 1), b: fixed(s2, 1) },
    });
  }

  const v1 = valueOf('V1');
  const v2 = valueOf('V2');
  if (v1 !== null && v2 !== null && v1 < 50 && v2 > 0) {
    signals.push({ key: 'capitalRegime.overview.signal.breadthAmount', params: {} });
  }

  // 覆盖最弱的一层：只提示「结论需打折」，不暗示哪层更重要
  let weakest: { layer: CapitalRegimeLayer; ok: number; total: number } | null = null;
  for (const layer of LAYER_ORDER) {
    const summary = summaries[layer];
    if (!summary) continue;
    const ok = summary.dataStatusCount.ok ?? 0;
    if (ok >= summary.total) continue;
    if (!weakest || ok / summary.total < weakest.ok / weakest.total) {
      weakest = { layer, ok, total: summary.total };
    }
  }
  if (weakest) {
    signals.push({
      key: 'capitalRegime.overview.signal.coverage',
      params: { layer: layerLabel(weakest.layer), n: weakest.ok, m: weakest.total },
    });
  }

  return signals;
}