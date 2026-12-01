import { ApiError, apiClient } from './apiClient';

const ACTIVE_ORG_STORAGE_KEY = 'aquabloom:active_organization_id';

export interface JobCreatePayload {
  dataset_version_id?: string;
  job_type: 'TRAINING' | 'ESTIMATION';
  config: Record<string, unknown>;
}

export interface JobResponse {
  job_id: string;
  status: string;
  status_url?: string;
  message?: string;
}

export interface TrainingMetrics {
  mae: number;
  rmse: number;
}

export interface ReproducibilityMetadata {
  processing_revision?: string | null;
}

export interface BaselineInfo {
  strategy: string;
  target_variable: string;
  prediction_value: number;
  train_sample_count: number;
  validation_sample_count: number;
}

export interface DatasetProvenanceSource {
  id: string;
  source_name?: string | null;
  checksum: string;
  is_synthetic: boolean;
  is_experimental: boolean;
}

export interface DatasetProvenance {
  dataset_id: string;
  version_id: string;
  version_number: string;
  manifest_checksum: string;
  origin: 'synthetic' | 'real' | 'mixed' | 'unknown';
  sources: DatasetProvenanceSource[];
  pilot_fixture?: {
    dataset_version?: string;
    scene_identifier?: string;
    random_seed?: number;
  } | null;
}

export interface PointPredictionItem {
  point_id?: string;
  station_id?: string | null;
  station_name?: string | null;
  station_code?: string | null;
  label?: string | null;
  quality?: string | null;
  latitude?: number | null;
  longitude?: number | null;
  predicted_value?: number | null;
  prediction_value?: number | null;
  value?: number | null;
  unit?: string | null;
  precision?: number | null;
  warning?: string | null;
  warnings?: string[];
}

export interface EstimationUncertaintyPayload {
  calibrated?: boolean;
  lower?: number | null;
  lower_bound?: number | null;
  upper?: number | null;
  upper_bound?: number | null;
  value?: number | null;
  unit?: string | null;
  [key: string]: unknown;
}

export interface PilotReportMethod {
  model: string;
  strategy: string;
  target_variable: string;
  split_strategy: string;
  split_ratio: number;
  configuration: Record<string, unknown>;
  code_version: string;
  environment: string;
}

export interface PilotReportResults {
  prediction_value: number;
  predictions: number[];
  unit: string;
  metrics: TrainingMetrics;
  train_sample_count: number;
  validation_sample_count: number;
}

export interface PilotReportManifestLink {
  manifest_checksum: string;
  storage_path?: string | null;
  sources: string[];
}

export interface PilotReportProvenance {
  dataset_id?: string | null;
  dataset_version_id: string;
  model_version_id?: string | null;
  manifest: PilotReportManifestLink;
}

export interface PilotReport {
  method: PilotReportMethod;
  results: PilotReportResults;
  limitations: string[];
  provenance: PilotReportProvenance;
}

export interface TrainingJobResult {
  model?: string;
  model_name?: string | null;
  training_job_id?: string | null;
  dataset_id?: string | null;
  model_artifact?: {
    job_id?: string | null;
    checksum?: string | null;
    storage_path?: string | null;
  } | null;
  baseline?: BaselineInfo;
  prediction_value?: number;
  estimated_value?: number;
  value?: number;
  chlorophyll_a?: number;
  clorofila_a?: number;
  predictions?: number[] | PointPredictionItem[];
  points?: PointPredictionItem[];
  metrics?: TrainingMetrics;
  reproducibility?: ReproducibilityMetadata | null;
  version?: string | null;
  dataset_version_id?: string | null;
  model_version_id?: string | null;
  unit?: string | null;
  precision?: number | null;
  unidad?: string | null;
  uncertainty?: number | EstimationUncertaintyPayload | null;
  uncertainty_calibrated?: boolean;
  usage_limits?: string[];
  warnings?: string[];
  status?: 'queued' | 'running' | 'completed' | 'failed' | string;
  point_count?: number;
  model_id?: string;
  artifact_checksum?: string;
  message?: string;
  acquisition_date?: string | null;
  scene_identifier?: string | null;
  provenance?: DatasetProvenance | null;
  limitations?: string[];
  pilot_report_id?: string | null;
  report_id?: string | null;
  pilot_report?: PilotReport | null;
  [key: string]: unknown;
}

export interface JobStatusResponse {
  job_id: string;
  id?: string;
  job_type: 'training' | 'modeling' | 'estimation';
  status: 'queued' | 'running' | 'completed' | 'failed';
  config: Record<string, unknown> | null;
  result: TrainingJobResult | null;
  dataset_version_id: string | null;
  model_version_id: string | null;
  scene_id?: string | null;
  pilot_report_id?: string | null;
  report_id?: string | null;
  requested_by: string | null;
  error_message: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  updated_at: string | null;
}

export function clearActiveOrganizationId(): void {
  try {
    window.sessionStorage.removeItem(ACTIVE_ORG_STORAGE_KEY);
  } catch {
    // Ignorar restricciones de almacenamiento en entornos sin sessionStorage.
  }
}

export function setActiveOrganizationId(organizationId: string): void {
  const normalized = organizationId.trim();
  if (!normalized) return;
  try {
    window.sessionStorage.setItem(ACTIVE_ORG_STORAGE_KEY, normalized);
  } catch {
    // Ignorar restricciones de almacenamiento en entornos sin sessionStorage.
  }
}

export async function getActiveOrganizationId(
  signal?: AbortSignal
): Promise<string | null> {
  try {
    const cached = window.sessionStorage.getItem(ACTIVE_ORG_STORAGE_KEY);
    if (cached) return cached;
  } catch {
    // Continuar con resolución desde la API si sessionStorage no está disponible.
  }

  try {
    const organizations = await apiClient.get<Array<{ id: string }>>(
      'organizations/',
      { signal }
    );
    const firstId = Array.isArray(organizations)
      ? (organizations[0]?.id ?? null)
      : null;
    if (firstId) {
      setActiveOrganizationId(firstId);
    }
    return firstId;
  } catch (error) {
    const errorName =
      error && typeof error === 'object' && 'name' in error
        ? (error as { name?: unknown }).name
        : null;

    if (
      (error instanceof ApiError &&
        (error.isCancelled || error.status === 401)) ||
      errorName === 'AbortError'
    ) {
      throw error;
    }

    return null;
  }
}

export const resolveOrganizationId = getActiveOrganizationId;

export const executionsService = {
  /**
   * Envía la solicitud para iniciar un trabajo asíncrono científico (S2-163 / S2-168 / S2-175).
   */
  async createJob(payload: JobCreatePayload): Promise<JobResponse> {
    const organizationId = await getActiveOrganizationId();
    const headers = organizationId
      ? { 'X-Organization-ID': organizationId }
      : undefined;
    return apiClient.post<JobResponse>('executions/jobs', payload, { headers });
  },

  /**
   * Consulta el estado actual de un trabajo científico en proceso.
   */
  async getJobStatus(
    jobId: string,
    signal?: AbortSignal
  ): Promise<JobStatusResponse> {
    const organizationId = await getActiveOrganizationId(signal);
    const headers = organizationId
      ? { 'X-Organization-ID': organizationId }
      : undefined;
    return apiClient.get<JobStatusResponse>(`executions/${jobId}`, {
      signal,
      headers,
    });
  },
};
