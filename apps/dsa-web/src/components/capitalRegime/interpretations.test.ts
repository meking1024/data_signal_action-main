import { describe, expect, it } from 'vitest';
import {
  buildSignals,
  gapMetrics,
  interpretMetric,
  pickMarketPhase,
  summaryMetrics,
} from './interpretations';
import type {
  CapitalRegimeLayer,
  CapitalRegimeLayerSummary,
  CapitalRegimeMetric,
  CapitalRegimeSnapshot,
} from '../../types/capitalRegime';

function metric(
  id: string,
  layer: CapitalRegimeLayer,
  value: number | null,
  detail: Record<string, unknown> = {},
  overrides: Partial<CapitalRegimeMetric> = {},
): CapitalRegimeMetric {
  return {
    id,
    name: `metric-${id}`,
    layer,
    value,
    unit: '%',
    dataStatus: value === null ? 'missing' : 'ok',
    implementationStatus: value === null ? 'not_implemented' : 'implemented',
    asOf: '2026-12-15',
    source: 'fixture',
    evidence: 'B',
    isDerived: false,
    sourceFamily: 'fixture',
    formula: '',
    detail,
    note: null,
    ...overrides,
  };
}

// 2026-12-15 真实读数快照（只保留断言需要的字段）
const env: CapitalRegimeMetric[] = [
  metric('E1', 'env', 53.46, { pe_ttm: 12.72, window_days: 261, window_sufficient: false }),
  metric('E2', 'env', 1.501),
  metric('E3', 'env', 4.86, {}, { asOf: '2026-12-14' }),
  metric('E4', 'env', -335.9, { cn_as_of: '2026-12-15', us_as_of: '2026-12-14' }),
  metric('E5', 'env', 1.28),
  metric('E6', 'env', 3.0, { anchor_instrument: '隔夜逆回购', anchor_rate_pct: 1.25 }),
  metric('E7', 'env', null),
  metric('E8', 'env', null, {}, { implementationStatus: 'pending_design' }),
  metric('E9', 'env', 6.7033),
  metric('E10', 'env', 1.4091),
];

const struct: CapitalRegimeMetric[] = [
  metric('S1', 'struct', 79.03, { total_mv_yi: 1153025, gdp_rolling_4q_yi: 1458982.5 }),
  metric('S2', 'struct', 33.9, { middle_pe: 32.6, window_months: 60, window_sufficient: true }),
  metric('S3', 'struct', 1.57, { pe_middle: 32.6 }),
  metric('S4', 'struct', null),
  metric('S5', 'struct', -9.02, { basis_pct: -2.3232, days_to_expiry: 94 }),
  metric('S6', 'struct', null, {}, { implementationStatus: 'pending_design' }),
  metric('S7', 'struct', 22126.36, { ma20_vs_ma60: 'below', close_vs_ma60: 'below', pos_in_60d_range: 5.1 }),
];

const vol: CapitalRegimeMetric[] = [
  metric('V1', 'vol', 38.48, { up_count: 2146, down_count: 3260, market_phase: 'postmarket' }),
  metric('V2', 'vol', 11.83, { market_phase: 'postmarket' }),
  metric('V3', 'vol', 0.6338, { market_phase: 'postmarket' }),
  metric('V4', 'vol', 0.904, { window_days: 5 }),
  metric('V5', 'vol', null),
];

const summary = (layer: CapitalRegimeLayer, total: number, ok: number): CapitalRegimeLayerSummary => ({
  layer,
  total,
  dataStatusCount: { ok, missing: total - ok },
  implementationStatusCount: { implemented: ok },
  coverageManifest: { numerator: ok, denominator: total },
  coverageEffective: { numerator: ok, denominator: ok },
});

const snapshot: CapitalRegimeSnapshot = {
  asOf: '2026-12-15',
  generatedAt: '2026-12-15T22:35:16',
  servedFrom: 'db',
  layers: { env, struct, vol },
  summaries: {
    env: summary('env', 10, 8),
    struct: summary('struct', 7, 5),
    vol: summary('vol', 5, 4),
  },
  notes: [],
};

describe('capitalRegime interpretations', () => {
  it('每层摘要只取白名单指标，且 V3 不重复计数', () => {
    expect(summaryMetrics('env', env).map((m) => m.id)).toEqual(['E5', 'E6', 'E4', 'E1']);
    expect(summaryMetrics('struct', struct).map((m) => m.id)).toEqual(['S1', 'S2', 'S3', 'S5']);
    expect(summaryMetrics('vol', vol).map((m) => m.id)).toEqual(['V1', 'V2', 'V4']);
  });

  it('17 项已实现指标都能生成解读，缺失项返回 null', () => {
    for (const item of [...env, ...struct, ...vol]) {
      const part = interpretMetric(item);
      if (item.value === null) {
        expect(part, item.id).toBeNull();
      } else {
        expect(part, item.id).not.toBeNull();
        expect(part?.key).toBe(`capitalRegime.interp.${item.id}`);
      }
    }
  });

  it('解读数值与参照物来自 detail，不凭空推算', () => {
    expect(interpretMetric(env[0])?.params).toMatchObject({ pe: '12.72', window: '261', pct: '53.5' });
    expect(interpretMetric(env[0])?.shortWindow).toBe(true);
    expect(interpretMetric(env[5])?.params).toMatchObject({ anchor: '隔夜逆回购', rate: '1.25', abs: '3' });
    expect(interpretMetric(env[3])?.params).toMatchObject({ v: '-336', direction: 'capitalRegime.interp.E4.inverted' });
    expect(interpretMetric(struct[4])?.params).toMatchObject({
      kind: 'capitalRegime.interp.S5.discount',
      basis: '2.32',
      annual: '9.02',
      days: '94',
    });
    expect(interpretMetric(struct[6])?.params).toMatchObject({
      state: 'capitalRegime.interp.S7.below',
      pos: '5.1',
    });
    expect(interpretMetric(vol[2])?.params).toMatchObject({ v: '0.6338', side: 'capitalRegime.interp.V3.below' });
    expect(interpretMetric(vol[3])?.params).toMatchObject({ v: '0.90', kind: 'capitalRegime.interp.V4.shrink' });
  });

  it('缺口逐项列出，未实现与缺失都不隐藏', () => {
    expect(gapMetrics(env).map((m) => m.id)).toEqual(['E7', 'E8']);
    expect(gapMetrics(struct).map((m) => m.id)).toEqual(['S4', 'S6']);
    expect(gapMetrics(vol).map((m) => m.id)).toEqual(['V5']);
  });

  it('相位取波动层的盘面相位', () => {
    expect(pickMarketPhase(vol)).toBe('postmarket');
    expect(pickMarketPhase(env)).toBeNull();
  });

  it('口径提示按事实触发：总量与等权分歧、家数与资金背离、覆盖最弱层', () => {
    const signals = buildSignals(snapshot.layers, snapshot.summaries, (layer) => layer);
    expect(signals.map((s) => s.key)).toEqual([
      'capitalRegime.overview.signal.scaleSplit',
      'capitalRegime.overview.signal.breadthAmount',
      'capitalRegime.overview.signal.coverage',
    ]);
    expect(signals[0].params).toMatchObject({ a: '79.0', b: '33.9' });
  });

  it('口径提示不因数据齐全而误报', () => {
    const quiet = {
      env: env.map((m) => ({ ...m, value: 1, dataStatus: 'ok' as const })),
      struct: [
        metric('S1', 'struct', 55),
        metric('S2', 'struct', 60, { middle_pe: 20, window_months: 60 }),
      ],
      vol: [metric('V1', 'vol', 60), metric('V2', 'vol', -2)],
    };
    const summaries = {
      env: summary('env', 10, 10),
      struct: summary('struct', 2, 2),
      vol: summary('vol', 2, 2),
    };
    expect(buildSignals(quiet, summaries, (layer) => layer)).toEqual([]);
  });
});