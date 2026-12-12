export type CapitalRegimeLayer = 'env' | 'struct' | 'vol';

export type CapitalRegimeDataStatus = 'ok' | 'stale' | 'missing' | 'failed' | 'not_applicable';

export type CapitalRegimeImplementationStatus = 'implemented' | 'pending_design' | 'not_implemented';

export interface CapitalRegimeMetric {
  id: string;
  name: string;
  layer: CapitalRegimeLayer;
  value: number | null;
  unit: string;
  dataStatus: CapitalRegimeDataStatus;
  implementationStatus: CapitalRegimeImplementationStatus;
  asOf: string | null;
  source: string;
  evidence: string;
  isDerived: boolean;
  sourceFamily: string;
  formula: string;
  detail: Record<string, unknown>;
  note: string | null;
}

export interface CapitalRegimeCoverage {
  numerator: number;
  denominator: number;
}

export interface CapitalRegimeLayerSummary {
  layer: CapitalRegimeLayer;
  total: number;
  dataStatusCount: Record<string, number>;
  implementationStatusCount: Record<string, number>;
  coverageManifest: CapitalRegimeCoverage;
  coverageEffective: CapitalRegimeCoverage;
}

export interface CapitalRegimeSnapshot {
  asOf: string | null;
  generatedAt: string;
  layers: Record<CapitalRegimeLayer, CapitalRegimeMetric[]>;
  summaries: Record<CapitalRegimeLayer, CapitalRegimeLayerSummary>;
  notes: string[];
}