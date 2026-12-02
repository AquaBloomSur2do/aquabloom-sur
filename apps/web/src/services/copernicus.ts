import { ApiError, apiClient } from './apiClient';
import { API_V1_BASE_URL, fetchWithSession } from './sessionFetch';
import type {
  AcquisitionJob,
  AcquisitionStatus,
  EstimateList,
  EstimatePoint,
  PreviewKind,
  PreviewSceneList,
} from '../types/copernicus';

/** Roles globales que la API deja solicitar descargas satelitales. */
export const ACQUISITION_WRITER_ROLES = [
  'admin',
  'administrador',
  'supervisor',
  'investigador',
];

/** Textos para los códigos de error del worker (`error_code`). */
const JOB_ERROR_MESSAGES: Record<string, string> = {
  provider_busy: 'Copernicus estaba ocupado; se reintentó sin éxito.',
  provider_network: 'No hubo conexión con Copernicus.',
  provider_rejected: 'Copernicus rechazó la solicitud.',
  provider_not_configured: 'El worker no tiene credenciales de Copernicus.',
  station_count_limit:
    'El lago no tiene estaciones activas (o tiene más de 20).',
  invalid_station: 'Una estación tiene coordenadas no válidas.',
  worker_interrupted: 'El worker se detuvo antes de terminar.',
  job_time_limit: 'La descarga superó el tiempo máximo.',
  storage_limit: 'Se alcanzó el límite de almacenamiento de evidencias.',
  lake_unavailable: 'El lago se desactivó durante el proceso.',
};

export const describeJobError = (code: string | null): string =>
  code ? (JOB_ERROR_MESSAGES[code] ?? `Error del proceso (${code}).`) : '';

export const isJobActive = (job: AcquisitionJob): boolean =>
  job.status === 'queued' || job.status === 'running';

export const copernicusApi = {
  previewScenes: (lakeId: string, startDate: string, endDate: string) =>
    apiClient.get<PreviewSceneList>(
      `lakes/${lakeId}/satellite-preview/scenes?${new URLSearchParams({
        start_date: startDate,
        end_date: endDate,
      })}`
    ),

  acquisitionStatus: () =>
    apiClient.get<AcquisitionStatus>('satellite-acquisition/status'),

  listJobs: async (lakeId: string): Promise<AcquisitionJob[]> => {
    const result = await apiClient.get<{ items?: AcquisitionJob[] }>(
      `lakes/${lakeId}/satellite-jobs`
    );
    return Array.isArray(result?.items) ? result.items : [];
  },

  createJob: (
    lakeId: string,
    startDate: string,
    endDate: string,
    requestKey: string
  ) =>
    apiClient.post<AcquisitionJob>(
      `lakes/${lakeId}/satellite-jobs`,
      { start_date: startDate, end_date: endDate },
      { headers: { 'X-Idempotency-Key': requestKey } }
    ),

  satelliteEstimates: async (lakeId: string): Promise<EstimatePoint[]> => {
    const result = await apiClient.get<EstimateList>(
      `lakes/${lakeId}/estimates?include_satellite=true`
    );
    const items = Array.isArray(result?.items) ? result.items : [];
    return items.filter((item) => item.source === 'satellite_acquisition');
  },
};

/**
 * PNG de la vista satelital con la sesión actual. Devuelve un `blob:` URL que el
 * llamador debe liberar con `URL.revokeObjectURL` cuando ya no lo muestre.
 */
export async function fetchPreviewImage(
  lakeId: string,
  sceneId: string,
  kind: PreviewKind
): Promise<string> {
  const params = new URLSearchParams({ scene_id: sceneId, kind });
  const url = `${API_V1_BASE_URL}/lakes/${lakeId}/satellite-preview/image?${params}`;
  let response: Response;
  try {
    response = await fetchWithSession(url);
  } catch (error) {
    throw new ApiError({
      message: 'Error de red o servidor no disponible',
      status: 0,
      isNetworkError: true,
      details: error instanceof Error ? error.message : String(error),
    });
  }
  if (!response.ok) {
    let message = 'No se pudo obtener la imagen satelital.';
    try {
      const payload = (await response.json()) as {
        message?: string;
        detail?: unknown;
      };
      if (payload.message) message = payload.message;
      else if (typeof payload.detail === 'string') message = payload.detail;
    } catch {
      // cuerpo no JSON: se conserva el mensaje genérico
    }
    throw new ApiError({ message, status: response.status });
  }
  return URL.createObjectURL(await response.blob());
}

export const describeCopernicusError = (
  error: unknown,
  fallback: string
): string => {
  if (error instanceof ApiError) {
    if (error.status === 401)
      return 'Tu sesión expiró. Vuelve a iniciar sesión.';
    if (error.message) return error.message;
  }
  return fallback;
};
