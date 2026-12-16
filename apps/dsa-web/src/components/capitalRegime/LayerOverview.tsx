import type React from 'react';
import { Info } from 'lucide-react';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import type { UiTextKey } from '../../i18n/uiText';
import type { CapitalRegimeLayer, CapitalRegimeSnapshot } from '../../types/capitalRegime';
import {
  buildSignals,
  gapMetrics,
  interpretMetric,
  pickMarketPhase,
  summaryMetrics,
  type InterpPart,
} from './interpretations';
import { buildVerdict } from './verdicts';

const LAYER_ORDER: CapitalRegimeLayer[] = ['env', 'struct', 'vol'];

/**
 * 三层总览：一屏给结论（L3 状态标签）+ 汇总（可读率 + 缺口）+ 依据（每层一句话）。
 * 结论只到「状态」这一层，不出分数、不排档位、不给动作。
 */
const LayerOverview: React.FC<{ snapshot: CapitalRegimeSnapshot }> = ({ snapshot }) => {
  const { t } = useUiLanguage();
  const layerLabel = (layer: CapitalRegimeLayer) => t(`capitalRegime.layer.${layer}` as UiTextKey);
  const layerDesc = (layer: CapitalRegimeLayer) =>
    t(`capitalRegime.layer.${layer}Desc` as UiTextKey);

  const signals = buildSignals(snapshot.layers, snapshot.summaries, layerLabel);

  // 参数值可能是另一条词条的 key（如方向词），这里做二级翻译；
  // 直接渲染会让页面出现 capitalRegime.interp.E6.higher 这样的裸 key。
  const renderInterp = (part: InterpPart): string => {
    const params = Object.fromEntries(
      Object.entries(part.params ?? {}).map(([name, value]) => [
        name,
        typeof value === 'string' && value.startsWith('capitalRegime.')
          ? t(value as UiTextKey)
          : value,
      ]),
    );
    return t(part.key as UiTextKey, params);
  };

  return (
    <div className="space-y-2">
      <div className="grid gap-2 md:grid-cols-3">
        {LAYER_ORDER.map((layer) => {
          const metrics = snapshot.layers[layer] ?? [];
          const summary = snapshot.summaries[layer];
          const okCount = summary?.dataStatusCount.ok ?? 0;
          const total = summary?.total ?? metrics.length;

          const parts = summaryMetrics(layer, metrics)
            .map((metric) => interpretMetric(metric))
            .filter((part): part is InterpPart => part !== null);
          const hasShortWindow = parts.some((part) => part.shortWindow);
          const sentence = parts.length
            ? parts.map(renderInterp).join('；')
            : t('capitalRegime.overview.noReading');
          const gaps = gapMetrics(metrics);
          const phase = layer === 'vol' ? pickMarketPhase(metrics) : null;
          const verdict = buildVerdict(layer, metrics);

          return (
            <div key={layer} className="rounded-xl border border-border/75 bg-card/85 px-4 py-3">
              <div className="flex items-baseline justify-between gap-2">
                <div className="min-w-0">
                  <span className="text-xs font-semibold text-foreground">{layerLabel(layer)}</span>
                  <span className="ml-1.5 text-[11px] text-muted-text">{layerDesc(layer)}</span>
                </div>
                <span className="shrink-0 text-[11px] tabular-nums text-muted-text">
                  {okCount} / {total} {t('capitalRegime.coverageReadable')}
                </span>
              </div>

              <div className="mt-1.5 flex flex-wrap items-center gap-1 text-[11px]">
                <span className="text-muted-text">{t('capitalRegime.verdict.label')}</span>
                {verdict.length > 0 ? (
                  verdict.map((key) => (
                    <span
                      key={key}
                      className="rounded-md border border-border/70 bg-surface/70 px-1.5 py-0.5 font-medium text-foreground"
                    >
                      {t(key as UiTextKey)}
                    </span>
                  ))
                ) : (
                  <span className="text-muted-text">{t('capitalRegime.verdict.insufficient')}</span>
                )}
              </div>

              <p className="mt-1.5 text-xs leading-5 text-foreground">
                {sentence}
                {hasShortWindow ? (
                  <span className="ml-1 text-muted-text">{t('capitalRegime.interp.windowShort')}</span>
                ) : null}
              </p>

              <div className="mt-1.5 space-y-0.5 text-[11px] leading-4 text-muted-text">
                {gaps.length > 0 ? (
                  <div>
                    <span className="text-secondary-text">{t('capitalRegime.overview.gaps')}: </span>
                    {gaps.map((gap) => `${gap.id} ${gap.name}`).join(' · ')}
                  </div>
                ) : null}
                {phase ? (
                  <div>
                    <span className="text-secondary-text">{t('capitalRegime.overview.phase')}: </span>
                    {phase}
                  </div>
                ) : null}
              </div>
            </div>
          );
        })}
      </div>

      {signals.length > 0 ? (
        <details className="rounded-lg border border-border/60 bg-surface/50 px-3 py-2 text-[11px] text-muted-text">
          <summary className="cursor-pointer select-none text-secondary-text">
            {t('capitalRegime.overview.signalsTitle')} ({signals.length})
          </summary>
          <ul className="mt-1.5 space-y-0.5">
            {signals.map((signal, index) => (
              <li key={`${signal.key}-${index}`}>· {renderInterp({ key: signal.key, params: signal.params })}</li>
            ))}
          </ul>
        </details>
      ) : null}

      <div className="flex items-start gap-1.5 rounded-lg border border-border/60 bg-surface/50 px-3 py-2 text-[11px] leading-4 text-muted-text">
        <Info className="mt-0.5 h-3 w-3 shrink-0" />
        <span>{t('capitalRegime.overview.legend')}</span>
      </div>

      <p className="px-1 text-[11px] leading-4 text-muted-text">
        {t('capitalRegime.overview.verdictNote')}
      </p>
    </div>
  );
};

export default LayerOverview;