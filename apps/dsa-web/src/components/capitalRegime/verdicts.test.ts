import { describe, expect, it } from 'vitest';
import { buildVerdict, VERDICT_THRESHOLDS } from './verdicts';
import type { CapitalRegimeLayer, CapitalRegimeMetric } from '../../types/capitalRegime';

function metric(id: string, layer: CapitalRegimeLayer, value: number | null): CapitalRegimeMetric {
  return {
    id,
    name: `name-${id}`,
    layer,
    value,
    unit: '%',
    dataStatus: value === null ? 'missing' : 'ok',
    implementationStatus: value === null ? 'not_implemented' : 'implemented',
    asOf: '2026-12-16',
    source: 'fixture',
    evidence: 'B',
    isDerived: false,
    sourceFamily: 'fixture',
    formula: '',
    detail: {},
    note: null,
  };
}

describe('buildVerdict', () => {
  it('环境层按 E6 溢价分四档，边界值归下一档', () => {
    const at = (premium: number | null) => buildVerdict('env', [metric('E6', 'env', premium)]);

    expect(at(0)).toEqual(['capitalRegime.verdict.env.easy']);
    expect(at(-12)).toEqual(['capitalRegime.verdict.env.easy']);
    expect(at(3)).toEqual(['capitalRegime.verdict.env.mildEasy']);
    expect(at(15)).toEqual(['capitalRegime.verdict.env.mildEasy']);
    expect(at(16)).toEqual(['capitalRegime.verdict.env.balanced']);
    expect(at(40)).toEqual(['capitalRegime.verdict.env.balanced']);
    expect(at(41)).toEqual(['capitalRegime.verdict.env.tight']);
  });

  it('环境层缺 E6 时不拿 E5 的绝对水平凑结论', () => {
    expect(buildVerdict('env', [metric('E5', 'env', 1.28)])).toEqual([]);
    expect(buildVerdict('env', [metric('E6', 'env', null)])).toEqual([]);
  });

  it('结构层位置与赔率各自独立判定', () => {
    expect(buildVerdict('struct', [metric('S2', 'struct', 29.9), metric('S3', 'struct', 2.5)])).toEqual([
      'capitalRegime.verdict.struct.posLow',
      'capitalRegime.verdict.struct.oddsThick',
    ]);
    expect(buildVerdict('struct', [metric('S2', 'struct', 30), metric('S3', 'struct', 1.0)])).toEqual([
      'capitalRegime.verdict.struct.posMid',
      'capitalRegime.verdict.struct.oddsThin',
    ]);
    expect(buildVerdict('struct', [metric('S2', 'struct', 70.1), metric('S3', 'struct', 0.99)])).toEqual([
      'capitalRegime.verdict.struct.posHigh',
      'capitalRegime.verdict.struct.oddsPoor',
    ]);
    // 只有位置、没有赔率时，仍给位置结论
    expect(buildVerdict('struct', [metric('S2', 'struct', 33.9)])).toEqual([
      'capitalRegime.verdict.struct.posMid',
    ]);
  });

  it('波动层量能与广度各自判定', () => {
    expect(buildVerdict('vol', [metric('V4', 'vol', 0.98), metric('V1', 'vol', 29.9)])).toEqual([
      'capitalRegime.verdict.vol.shrink',
      'capitalRegime.verdict.vol.broadWeak',
    ]);
    expect(buildVerdict('vol', [metric('V4', 'vol', 1.0), metric('V1', 'vol', 50)])).toEqual([
      'capitalRegime.verdict.vol.flat',
      'capitalRegime.verdict.vol.split',
    ]);
    expect(buildVerdict('vol', [metric('V4', 'vol', 1.02), metric('V1', 'vol', 70.1)])).toEqual([
      'capitalRegime.verdict.vol.expand',
      'capitalRegime.verdict.vol.broadStrong',
    ]);
  });

  it('阈值集中在一处，改动会影响判定', () => {
    expect(VERDICT_THRESHOLDS.envPremium).toEqual({ easy: 0, mildEasy: 15, balanced: 40 });
    expect(VERDICT_THRESHOLDS.structPercentile).toEqual({ low: 30, high: 70 });
    expect(VERDICT_THRESHOLDS.structSpread).toEqual({ thick: 2.5, thin: 1.0 });
    expect(VERDICT_THRESHOLDS.volVolume).toEqual({ shrink: 0.98, expand: 1.02 });
    expect(VERDICT_THRESHOLDS.volBreadth).toEqual({ weak: 30, strong: 70 });
  });
});