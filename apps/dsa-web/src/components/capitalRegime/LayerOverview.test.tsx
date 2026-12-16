import { describe, expect, it } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import LayerOverview from './LayerOverview';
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
    name: `name-${id}`,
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
  layers: {
    env: [
      metric('E1', 'env', 53.46, { pe_ttm: 12.72, window_days: 261, window_sufficient: false }),
      metric('E4', 'env', -335.9),
      metric('E5', 'env', 1.28),
      metric('E6', 'env', 3.0, { anchor_instrument: '隔夜逆回购', anchor_rate_pct: 1.25 }),
      metric('E7', 'env', null),
      metric('E8', 'env', null, {}, { implementationStatus: 'pending_design' }),
    ],
    struct: [
      metric('S1', 'struct', 79.03),
      metric('S2', 'struct', 33.9, { middle_pe: 32.6, window_months: 60, window_sufficient: true }),
      metric('S3', 'struct', 1.57),
      metric('S5', 'struct', -9.02, { basis_pct: -2.3232, days_to_expiry: 94 }),
      metric('S4', 'struct', null),
      metric('S6', 'struct', null, {}, { implementationStatus: 'pending_design' }),
    ],
    vol: [
      metric('V1', 'vol', 38.48, { up_count: 2146, down_count: 3260, market_phase: 'postmarket' }),
      metric('V2', 'vol', 11.83),
      metric('V3', 'vol', 0.6338),
      metric('V4', 'vol', 0.904),
      metric('V5', 'vol', null),
    ],
  },
  summaries: {
    env: summary('env', 10, 8),
    struct: summary('struct', 7, 5),
    vol: summary('vol', 5, 4),
  },
  notes: [],
};

function render(): string {
  return renderToStaticMarkup(<LayerOverview snapshot={snapshot} />);
}

describe('LayerOverview', () => {
  it('渲染三层摘要、可读率、缺口与相位', () => {
    const html = render();

    expect(html).toContain('8 / 10');
    expect(html).toContain('5 / 7');
    expect(html).toContain('4 / 5');

    // 环境层：一句话里同时有 DR007 与政策利率参照物
    expect(html).toContain('DR007 1.28%');
    expect(html).toContain('隔夜逆回购 1.25%');
    expect(html).toContain('高 3bp');

    // 结构层：S5 用未年化基差描述贴水
    expect(html).toContain('贴水 2.32%');
    expect(html).toContain('94 天到期');

    // 波动层：广度与量比
    expect(html).toContain('上涨 2146 家 / 下跌 3260 家');
    expect(html).toContain('0.90 倍');

    // 缺口逐项显示，不隐藏
    expect(html).toContain('E7 name-E7');
    expect(html).toContain('S6 name-S6');
    expect(html).toContain('V5 name-V5');

    // 相位与窗口不足提示
    expect(html).toContain('postmarket');
    expect(html).toContain('窗口不足');
  });

  it('口径提示默认折叠，标题带条数', () => {
    const html = render();
    expect(html).toContain('<details');
    expect(html).toContain('口径提示');
    expect(html).toContain('(3)');
  });

  it('每层给出一条结论标签，并保留依据句', () => {
    const html = render();

    // 环境层：E6 = 3bp，落在 0–15bp 贴价带
    expect(html).toContain('资金面中性偏松');
    // 结构层：S2 = 33.9 分位居中，S3 = 1.57pp 有补偿但不厚
    expect(html).toContain('位置居中');
    expect(html).toContain('赔率不厚');
    // 波动层：V4 = 0.904 缩量，V1 = 38.48 分化
    expect(html).toContain('缩量');
    expect(html).toContain('分化');
    // 结论之后仍要给判据，不止一个标签
    expect(html).toContain('DR007 1.28%');
  });

  it('关键判据缺失时不给结论，也不拿别的指标凑', () => {
    const withoutVerdictInputs: CapitalRegimeSnapshot = {
      ...snapshot,
      layers: {
        env: [snapshot.layers.env[0]],
        struct: [snapshot.layers.struct[0]],
        vol: [snapshot.layers.vol[0]],
      },
    };
    const html = renderToStaticMarkup(<LayerOverview snapshot={withoutVerdictInputs} />);

    expect(html).toContain('关键判据缺失');
    expect(html).not.toContain('资金面中性偏松');
  });

  it('渲染结果不含动作词与评分档位', () => {
    const html = render();
    for (const word of ['加仓', '减仓', '买入', '卖出', '仓位', '目标价', '评分', '档位']) {
      expect(html).not.toContain(word);
    }
  });
});