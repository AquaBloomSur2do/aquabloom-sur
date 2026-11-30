import { apiClient } from './apiClient';
import { resolveOrganizationId } from './executions';
import type { JobStatusResponse } from './executions';

export const MISSING_REFERENCE_LABEL = 'No informado';

export interface PilotReportSource {
  id: string;
  name: string;
  checksum: string;
}

export interface PilotManifestLink {
  manifest_checksum: string;
  storage_path: string;
  sources: PilotReportSource[] | 'No informado';
}

export interface PilotReportMethod {
  model: string;
  strategy: string;
  target_variable: string;
  split_strategy: string;
  split_ratio: number;
  configuration?: Record<string, unknown>;
  code_version: string;
  environment: string;
}

export interface PilotReportResults {
  prediction_value: number;
  unit?: string;
  predictions: number[];
  metrics: {
    mae: number;
    rmse: number;
  };
  train_sample_count: number;
  validation_sample_count: number;
}

export interface PilotReportProvenance {
  dataset_id: string;
  dataset_version_id: string;
  scene_id?: string | null;
  scene_identifier?: string | null;
  model_version_id?: string | null;
  execution_job_id?: string | null;
  manifest: PilotManifestLink;
}

export interface PilotReportContent {
  job_type: 'training' | 'estimation' | string;
  status: 'completed' | 'failed' | string;
  generated_at: string;
  method: PilotReportMethod;
  results: PilotReportResults;
  limitations: string[];
  provenance: PilotReportProvenance;
}

export interface SavedPilotReport {
  report_id: string;
  id?: string;
  job_id: string;
  organization_id: string;
  dataset_version_id: string | null;
  model_version_id: string | null;
  title: string | null;
  report: PilotReportContent;
  created_by: string | null;
  created_at: string;
  updated_at: string | null;
}

type PilotReportResponse = Omit<SavedPilotReport, 'report_id'> & {
  report_id?: string;
};

export function resolvePilotReportId(
  job: Pick<JobStatusResponse, 'pilot_report_id' | 'report_id' | 'result'>,
): string | null {
  const candidates = [
    job.pilot_report_id,
    job.report_id,
    job.result?.pilot_report_id,
    job.result?.report_id,
  ];
  return (
    candidates.find(
      (candidate): candidate is string =>
        typeof candidate === 'string' && candidate.trim().length > 0,
    )?.trim() ?? null
  );
}

export function formatPilotReference(
  ...candidates: Array<string | null | undefined>
): string {
  for (const candidate of candidates) {
    if (typeof candidate === 'string') {
      const normalized = candidate.trim();
      if (normalized.length > 0 && normalized !== MISSING_REFERENCE_LABEL) {
        return normalized;
      }
    }
  }
  return MISSING_REFERENCE_LABEL;
}

export const pilotReportsService = {
  /**
   * Consulta el detalle de un informe piloto guardado por su identificador UUID (S3-59 / S3-60).
   */
  async getPilotReportById(
    reportId: string,
    signal?: AbortSignal,
  ): Promise<SavedPilotReport> {
    const normalizedId = reportId.trim();
    const organizationId = await resolveOrganizationId(signal);
    const headers = organizationId
      ? { 'X-Organization-ID': organizationId }
      : undefined;
    const report = await apiClient.get<PilotReportResponse>(
      `pilot-reports/${encodeURIComponent(normalizedId)}`,
      {
        signal,
        headers,
      },
    );
    const returnedId = report.report_id?.trim() || report.id?.trim();
    if (!returnedId) {
      throw new Error('La API no informó el identificador del informe piloto.');
    }
    if (returnedId !== normalizedId) {
      throw new Error('La API devolvió un informe piloto distinto al solicitado.');
    }
    return { ...report, report_id: returnedId };
  },
};
