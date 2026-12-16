import type {
  CapitalRegimeCoverage,
  CapitalRegimeDataStatus,
  CapitalRegimeImplementationStatus,
  CapitalRegimeLayer,
  CapitalRegimeLayerSummary,
  CapitalRegimeMetric,
  CapitalRegimeSnapshot,
} from '../types/capitalRegime';
import apiClient from './index';

type RawMetric = {
  id: string;
  name: string;
  layer: CapitalRegimeLayer;
  value: number | null;
  unit: string;
  data_status: CapitalRegimeDataStatus;
  implementation_status: CapitalRegimeImplementationStatus;
  as_of: string | null;
  source: string;
  evidence: string;
  is_derived: boolean;
  source_family: string;
  formula: string;
  detail: Record<string, unknown>;
  note: string | null;
};

type RawSummary = {
  layer: CapitalRegimeLayer;
  total: number;
  data_status_count: Record<string, number>;
  implementation_status_count: Record<string, number>;
  coverage_manifest: CapitalRegimeCoverage;
  coverage_effective: CapitalRegimeCoverage;
};

type RawSnapshot = {
  as_of: string | null;
  generated_at: string;
  layers: Record<string, RawMetric[]>;
  summaries: Record<string, RawSummary>;
  notes: string[];
  served_from?: string;
};

function mapMetric(raw: RawMetric): CapitalRegimeMetric {
  return {
    id: raw.id,
    name: raw.name,
    layer: raw.layer,
    value: raw.value,
    unit: raw.unit,
    dataStatus: raw.data_status,
    implementationStatus: raw.implementation_status,
    asOf: raw.as_of,
    source: raw.source,
    evidence: raw.evidence,
    isDerived: raw.is_derived,
    sourceFamily: raw.source_family,
    formula: raw.formula,
    detail: raw.detail ?? {},
    note: raw.note,
  };
}

function mapSummary(raw: RawSummary): CapitalRegimeLayerSummary {
  return {
    layer: raw.layer,
    total: raw.total,
    dataStatusCount: raw.data_status_count ?? {},
    implementationStatusCount: raw.implementation_status_count ?? {},
    coverageManifest: raw.coverage_manifest,
    coverageEffective: raw.coverage_effective,
  };
}

// The full snapshot can take ~60s on a cold cache (CNH HIBOR upstream),
// so this request overrides the client-wide 30s timeout.
const COLD_START_TIMEOUT_MS = 150000;

export const capitalRegimeApi = {
  async getSnapshot(
    layers?: CapitalRegimeLayer[],
    options?: { refresh?: boolean },
  ): Promise<CapitalRegimeSnapshot> {
    const params: Record<string, string> = {};
    if (layers && layers.length) params.layers = layers.join(',');
    if (options?.refresh) params.refresh = 'true';
    const response = await apiClient.get<RawSnapshot>('/api/v1/capital-regime', {
      params: Object.keys(params).length ? params : undefined,
      timeout: COLD_START_TIMEOUT_MS,
    });
    const raw = response.data;
    const layersMap = raw.layers ?? {};
    const summariesMap = raw.summaries ?? {};
    return {
      asOf: raw.as_of,
      generatedAt: raw.generated_at,
      servedFrom: raw.served_from === 'db' ? 'db' : 'fresh',
      layers: {
        env: (layersMap.env ?? []).map(mapMetric),
        struct: (layersMap.struct ?? []).map(mapMetric),
        vol: (layersMap.vol ?? []).map(mapMetric),
      },
      summaries: {
        env: mapSummary(summariesMap.env),
        struct: mapSummary(summariesMap.struct),
        vol: mapSummary(summariesMap.vol),
      },
      notes: raw.notes ?? [],
    };
  },
};