import type React from 'react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Info, Landmark, RefreshCw } from 'lucide-react';
import { capitalRegimeApi } from '../api/capitalRegime';
import { AppPage, Badge, Button, Card, EmptyState, InlineAlert, Loading, PageHeader } from '../components/common';
import { useUiLanguage } from '../contexts/UiLanguageContext';
import type {
  CapitalRegimeDataStatus,
  CapitalRegimeLayer,
  CapitalRegimeLayerSummary,
  CapitalRegimeMetric,
  CapitalRegimeSnapshot,
} from '../types/capitalRegime';
import { formatDateTime } from '../utils/format';

type LayerFilter = 'all' | CapitalRegimeLayer;

const LAYER_ORDER: CapitalRegimeLayer[] = ['env', 'struct', 'vol'];

function dataStatusVariant(status: CapitalRegimeDataStatus): 'success' | 'warning' | 'danger' | 'info' | 'default' {
  if (status === 'ok') return 'success';
  if (status === 'stale') return 'warning';
  if (status === 'failed') return 'danger';
  if (status === 'not_applicable') return 'info';
  return 'default';
}

function formatValue(metric: CapitalRegimeMetric): string {
  if (metric.value === null || metric.value === undefined) return '--';
  return String(metric.value);
}

const MetricCard: React.FC<{ metric: CapitalRegimeMetric }> = ({ metric }) => {
  const { t } = useUiLanguage();
  const isGap = metric.value === null;

  const statusBadge =
    metric.implementationStatus === 'pending_design' ? (
      <Badge variant="warning">{t('capitalRegime.implPending')}</Badge>
    ) : metric.implementationStatus === 'not_implemented' ? (
      <Badge variant="default">{t('capitalRegime.implMissing')}</Badge>
    ) : (
      <Badge variant={dataStatusVariant(metric.dataStatus)}>
        {t(`capitalRegime.status.${metric.dataStatus}` as Parameters<typeof t>[0])}
      </Badge>
    );

  return (
    <div
      className="flex h-full flex-col rounded-xl border border-border/70 bg-surface/60 p-3"
      title={`${metric.formula}\n${metric.source}`}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="flex items-baseline gap-1.5">
            <span className="font-mono text-xs text-muted-text">{metric.id}</span>
            <span className="truncate text-sm font-semibold text-foreground">{metric.name}</span>
          </div>
          <div className="mt-0.5 text-[11px] text-muted-text">
            {metric.isDerived ? t('capitalRegime.derived') : t('capitalRegime.raw')} · {metric.evidence}
          </div>
        </div>
        <div className="shrink-0">{statusBadge}</div>
      </div>

      <div className="mt-3 flex items-baseline gap-1">
        <span
          className={
            isGap
              ? 'text-xl font-semibold tabular-nums text-muted-text'
              : 'text-2xl font-semibold tabular-nums text-foreground'
          }
        >
          {formatValue(metric)}
        </span>
        {!isGap ? <span className="text-xs text-secondary-text">{metric.unit}</span> : null}
      </div>

      <div className="mt-2 text-[11px] leading-4 text-muted-text">
        {metric.asOf ? <div>{t('capitalRegime.asOf')}: {metric.asOf}</div> : null}
        {metric.note ? <div className="mt-1 line-clamp-3 text-secondary-text">{metric.note}</div> : null}
      </div>
    </div>
  );
};

const LayerBlock: React.FC<{
  layer: CapitalRegimeLayer;
  metrics: CapitalRegimeMetric[];
  summary?: CapitalRegimeLayerSummary;
}> = ({ layer, metrics, summary }) => {
  const { t } = useUiLanguage();
  const titleKey = `capitalRegime.layer.${layer}` as Parameters<typeof t>[0];
  const descKey = `capitalRegime.layer.${layer}Desc` as Parameters<typeof t>[0];

  return (
    <Card
      title={t(titleKey)}
      subtitle={t(descKey)}
      variant="bordered"
      padding="md"
      className="space-y-3"
    >
      {summary ? (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-text">
          <span>
            {t('capitalRegime.coverageReadable')}: {summary.coverageManifest.numerator}/{summary.coverageManifest.denominator}
          </span>
          <span>
            {t('capitalRegime.coverageEffective')}: {summary.coverageEffective.numerator}/{summary.coverageEffective.denominator}
          </span>
          <span>
            {t('capitalRegime.implCount')}: {summary.implementationStatusCount.implemented ?? 0}/{summary.total}
          </span>
        </div>
      ) : null}

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4">
        {metrics.map((metric) => (
          <MetricCard key={metric.id} metric={metric} />
        ))}
      </div>
    </Card>
  );
};

const CapitalRegimePage: React.FC = () => {
  const { t } = useUiLanguage();
  const [snapshot, setSnapshot] = useState<CapitalRegimeSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [activeLayer, setActiveLayer] = useState<LayerFilter>('all');
  const requestGeneration = useRef(0);

  useEffect(() => {
    document.title = `${t('capitalRegime.title')} - DSA`;
  }, [t]);

  const load = useCallback(async () => {
    const generation = ++requestGeneration.current;
    setLoading(true);
    setError('');
    try {
      const next = await capitalRegimeApi.getSnapshot();
      if (generation !== requestGeneration.current) return;
      setSnapshot(next);
    } catch {
      if (generation !== requestGeneration.current) return;
      setSnapshot(null);
      setError(t('capitalRegime.loadError'));
    } finally {
      if (generation === requestGeneration.current) setLoading(false);
    }
  }, [t]);

  useEffect(() => {
    void load();
    return () => {
      requestGeneration.current += 1;
    };
  }, [load]);

  const visibleLayers = useMemo(
    () => (activeLayer === 'all' ? LAYER_ORDER : [activeLayer]),
    [activeLayer],
  );

  const filters: Array<{ value: LayerFilter; label: string }> = [
    { value: 'all', label: t('capitalRegime.filterAll') },
    { value: 'env', label: t('capitalRegime.layer.env') },
    { value: 'struct', label: t('capitalRegime.layer.struct') },
    { value: 'vol', label: t('capitalRegime.layer.vol') },
  ];

  return (
    <AppPage className="space-y-5">
      <PageHeader
        eyebrow="Capital Regime"
        title={t('capitalRegime.title')}
        description={t('capitalRegime.description')}
      />

      <InlineAlert variant="info" title={t('capitalRegime.disclaimerTitle')} message={t('capitalRegime.disclaimer')} />

      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap gap-1.5">
          {filters.map((filter) => {
            const active = activeLayer === filter.value;
            return (
              <button
                key={filter.value}
                type="button"
                aria-pressed={active}
                onClick={() => setActiveLayer(filter.value)}
                className={
                  active
                    ? 'rounded-lg border border-[hsl(var(--primary))]/40 bg-[hsl(var(--primary))]/10 px-3 py-1.5 text-xs font-medium text-[hsl(var(--primary))]'
                    : 'rounded-lg border border-border/70 px-3 py-1.5 text-xs font-medium text-secondary-text transition-colors hover:bg-hover hover:text-foreground'
                }
              >
                {filter.label}
              </button>
            );
          })}
        </div>
        <div className="flex items-center gap-2">
          {snapshot ? (
            <span className="text-xs text-muted-text">
              {t('capitalRegime.generatedAt')}: {formatDateTime(snapshot.generatedAt)}
            </span>
          ) : null}
          <Button
            size="sm"
            variant="secondary"
            isLoading={loading}
            loadingText={t('capitalRegime.refreshing')}
            onClick={() => void load()}
          >
            <RefreshCw className="h-4 w-4" />
            {t('capitalRegime.refresh')}
          </Button>
        </div>
      </div>

      {error ? (
        <InlineAlert
          variant="danger"
          title={t('capitalRegime.loadErrorTitle')}
          message={error}
          action={
            <Button size="sm" variant="secondary" onClick={() => void load()}>
              {t('common.retry')}
            </Button>
          }
        />
      ) : null}

      {loading && !snapshot ? (
        <div className="space-y-2">
          <Loading label={t('capitalRegime.loading')} />
          <p className="text-center text-xs text-muted-text">{t('capitalRegime.loadingHint')}</p>
        </div>
      ) : null}

      {!loading && !error && snapshot && snapshot.layers.env.length + snapshot.layers.struct.length + snapshot.layers.vol.length === 0 ? (
        <EmptyState
          icon={<Landmark className="h-6 w-6" />}
          title={t('capitalRegime.emptyTitle')}
          description={t('capitalRegime.emptyDescription')}
        />
      ) : null}

      {snapshot ? (
        <>
          <div className="grid gap-3 md:grid-cols-3">
            {LAYER_ORDER.map((layer) => {
              const summary = snapshot.summaries[layer];
              if (!summary) return null;
              return (
                <div key={layer} className="rounded-xl border border-border/75 bg-card/85 px-4 py-3">
                  <div className="text-xs text-secondary-text">
                    {t(`capitalRegime.layer.${layer}` as Parameters<typeof t>[0])}
                  </div>
                  <div className="mt-2 text-2xl font-semibold text-foreground">
                    {summary.dataStatusCount.ok ?? 0}
                    <span className="text-sm font-normal text-muted-text">
                      {' / '}
                      {summary.total} {t('capitalRegime.coverageReadable')}
                    </span>
                  </div>
                  <div className="mt-1 text-xs text-muted-text">
                    {t('capitalRegime.tileNote', {
                      pending: summary.implementationStatusCount.pending_design ?? 0,
                      missing: summary.implementationStatusCount.not_implemented ?? 0,
                    })}
                  </div>
                </div>
              );
            })}
          </div>

          {snapshot.notes.length > 0 ? (
            <div className="flex items-start gap-2 rounded-lg border border-border/60 bg-surface/50 px-3 py-2 text-xs text-muted-text">
              <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <div className="space-y-0.5">
                {snapshot.notes.map((note) => (
                  <div key={note}>{note}</div>
                ))}
              </div>
            </div>
          ) : null}

          {visibleLayers.map((layer) => (
            <LayerBlock
              key={layer}
              layer={layer}
              metrics={snapshot.layers[layer] ?? []}
              summary={snapshot.summaries[layer]}
            />
          ))}
        </>
      ) : null}
    </AppPage>
  );
};

export default CapitalRegimePage;