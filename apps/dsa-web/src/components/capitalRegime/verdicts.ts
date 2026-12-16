import type { CapitalRegimeLayer, CapitalRegimeMetric } from '../../types/capitalRegime';

/**
 * 判定区间（L3）：全部为经验设定、未经回测。
 *
 * 只把当期读数归到一句话状态上，不合成评分、不排档位、不触发动作。
 * 改区间时同步更新 `capitalRegime.overview.verdictNote`（页面脚注会写出这些数字）。
 */
export const VERDICT_THRESHOLDS = {
  /** DR007 − 政策利率，单位 bp */
  envPremium: { easy: 0, mildEasy: 15, balanced: 40 },
  /** 等权估值（中位 PE）近 60 个月分位，单位 % */
  structPercentile: { low: 30, high: 70 },
  /** 股债利差，单位 pp */
  structSpread: { thick: 2.5, thin: 1.0 },
  /** 广度（上涨家数占比），单位 % */
  volBreadth: { weak: 30, strong: 70 },
  /** 量比（当日 ÷ 5 日均额） */
  volVolume: { shrink: 0.98, expand: 1.02 },
} as const;

function valueOf(metrics: CapitalRegimeMetric[], id: string): number | null {
  const metric = metrics.find((item) => item.id === id);
  const value = metric?.value;
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

/** 环境层：只认 E6（短端回购相对政策利率的溢价），拿不到就不给结论 */
function envTags(metrics: CapitalRegimeMetric[]): string[] {
  const premium = valueOf(metrics, 'E6');
  if (premium === null) return [];
  const { easy, mildEasy, balanced } = VERDICT_THRESHOLDS.envPremium;
  if (premium <= easy) return ['capitalRegime.verdict.env.easy'];
  if (premium <= mildEasy) return ['capitalRegime.verdict.env.mildEasy'];
  if (premium <= balanced) return ['capitalRegime.verdict.env.balanced'];
  return ['capitalRegime.verdict.env.tight'];
}

/** 结构层：位置看 S2（等权估值分位），赔率看 S3（股债利差） */
function structTags(metrics: CapitalRegimeMetric[]): string[] {
  const tags: string[] = [];

  const percentile = valueOf(metrics, 'S2');
  if (percentile !== null) {
    const { low, high } = VERDICT_THRESHOLDS.structPercentile;
    if (percentile < low) tags.push('capitalRegime.verdict.struct.posLow');
    else if (percentile > high) tags.push('capitalRegime.verdict.struct.posHigh');
    else tags.push('capitalRegime.verdict.struct.posMid');
  }

  const spread = valueOf(metrics, 'S3');
  if (spread !== null) {
    const { thick, thin } = VERDICT_THRESHOLDS.structSpread;
    if (spread >= thick) tags.push('capitalRegime.verdict.struct.oddsThick');
    else if (spread >= thin) tags.push('capitalRegime.verdict.struct.oddsThin');
    else tags.push('capitalRegime.verdict.struct.oddsPoor');
  }

  return tags;
}

/** 波动层：量能看 V4，内部结构看 V1 */
function volTags(metrics: CapitalRegimeMetric[]): string[] {
  const tags: string[] = [];

  const volume = valueOf(metrics, 'V4');
  if (volume !== null) {
    const { shrink, expand } = VERDICT_THRESHOLDS.volVolume;
    if (volume <= shrink) tags.push('capitalRegime.verdict.vol.shrink');
    else if (volume >= expand) tags.push('capitalRegime.verdict.vol.expand');
    else tags.push('capitalRegime.verdict.vol.flat');
  }

  const breadth = valueOf(metrics, 'V1');
  if (breadth !== null) {
    const { weak, strong } = VERDICT_THRESHOLDS.volBreadth;
    if (breadth < weak) tags.push('capitalRegime.verdict.vol.broadWeak');
    else if (breadth > strong) tags.push('capitalRegime.verdict.vol.broadStrong');
    else tags.push('capitalRegime.verdict.vol.split');
  }

  return tags;
}

/**
 * 每层的判定标签（1–2 个 i18n key）。
 * 关键判据缺失时返回空数组，由组件显示「本期不给结论」，不拿别的指标凑。
 */
export function buildVerdict(
  layer: CapitalRegimeLayer,
  metrics: CapitalRegimeMetric[],
): string[] {
  if (layer === 'env') return envTags(metrics);
  if (layer === 'struct') return structTags(metrics);
  return volTags(metrics);
}