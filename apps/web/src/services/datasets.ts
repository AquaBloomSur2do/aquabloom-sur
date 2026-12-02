// Cliente de la API de datasets en PostgreSQL (AQU-490 / AQU-491) y de las altas
// de muestras y observaciones NDCI que alimentan el CSV de entrenamiento.
import { ApiError, apiClient } from './apiClient';
import { AUTH_BASE_URL, getAccessToken, refreshSession } from './authSession';
import type {
  DatasetDecision,
  DatasetDecisionValue,
  DatasetReviewResponse,
  DatasetVersionState,
  IncorporateCandidatesResult,
  TrainingFileManifest,
} from '../types/dataset';

/** Mismos roles que `domain_dataset.APPROVAL_ROLES` en la API. */
export const DATASET_APPROVAL_ROLES = ['admin', 'administrador', 'supervisor'];
/** Roles que pueden registrar muestras (`SAMPLE_WRITER_ROLES`). */
export const SAMPLE_WRITER_ROLES = ['admin', 'administrador', 'supervisor', 'investigador'];

/** Transiciones de `domain_dataset.ALLOWED_STATE_TRANSITIONS`. */
export const ALLOWED_TRANSITIONS: Record<DatasetVersionState, DatasetVersionState[]> = {
  DRAFT: ['IN_REVIEW', 'ARCHIVED'],
  IN_REVIEW: ['APPROVED', 'DRAFT', 'ARCHIVED'],
  APPROVED: ['PUBLISHED', 'DRAFT', 'ARCHIVED'],
  PUBLISHED: ['ARCHIVED'],
  ARCHIVED: [],
};

/** Escenas y decisiones quedan fijas desde APPROVED (`is_version_content_locked`). */
export const isContentLocked = (state: DatasetVersionState): boolean =>
  state === 'APPROVED' || state === 'PUBLISHED' || state === 'ARCHIVED';

export const normalizeState = (raw: string | null | undefined): DatasetVersionState => {
  const upper = String(raw ?? 'DRAFT').trim().toUpperCase();
  return (Object.keys(ALLOWED_TRANSITIONS) as DatasetVersionState[]).includes(
    upper as DatasetVersionState,
  )
    ? (upper as DatasetVersionState)
    : 'DRAFT';
};

// Se piden 100 por nivel (el máximo) para no cortar escenas ni decisiones.
const REVIEW_QUERY = [
  'page_size=100',
  'version_page_size=100',
  'membership_page_size=100',
  'decision_page_size=100',
  'org_membership_page_size=100',
].join('&');

export const datasetsApi = {
  review: () => apiClient.get<DatasetReviewResponse>(`datasets/review?${REVIEW_QUERY}`),

  addScenes: (versionId: string, sceneIds: string[]) =>
    apiClient.post<IncorporateCandidatesResult>(
      `datasets/versions/${versionId}/candidates`,
      { candidate_ids: sceneIds },
    ),

  decide: (membershipId: string, decision: DatasetDecisionValue, reason: string) =>
    apiClient.post<DatasetDecision>(`datasets/memberships/${membershipId}/decisions`, {
      decision,
      reason,
    }),

  changeState: (versionId: string, state: DatasetVersionState) =>
    apiClient.patch<{ state?: string; status?: string; published_at?: string | null }>(
      `datasets/versions/${versionId}/state`,
      { state },
    ),

  trainingFile: (versionId: string) =>
    apiClient.get<TrainingFileManifest>(`datasets/versions/${versionId}/training-file`),

  createSample: (body: {
    station_id: string;
    chlorophyll_a_ug_l: number;
    collected_at: string;
    metadata?: Record<string, unknown>;
  }) => apiClient.post<{ id: string }>('samples', body),

  createNdciObservation: (body: {
    scene_id: string;
    sample_id: string;
    index_value: number;
    quality: 'OPTIMA' | 'ACEPTABLE';
  }) =>
    apiClient.post<{ id: string }>('observations', {
      ...body,
      // La API exige al menos una banda; se guarda el NDCI como su propia banda.
      bands: { NDCI: body.index_value },
      spectral_index: 'NDCI',
      unit: 'adimensional',
    }),
};

async function fetchWithSession(url: string): Promise<Response> {
  const send = () => {
    const token = getAccessToken();
    return fetch(url, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
  };
  let response = await send();
  if (response.status === 401 && (await refreshSession())) {
    response = await send();
  }
  return response;
}

/**
 * Descarga el CSV de entrenamiento (`download_url` del manifiesto) con la sesión
 * actual y lo entrega al navegador como archivo.
 */
export async function downloadTrainingFile(
  downloadUrl: string,
  filename: string,
): Promise<void> {
  const url = /^https?:\/\//.test(downloadUrl) ? downloadUrl : `${AUTH_BASE_URL}${downloadUrl}`;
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
    let message = 'No se pudo descargar el CSV de entrenamiento.';
    try {
      const payload = (await response.json()) as { message?: string; detail?: string };
      message = payload.message || payload.detail || message;
    } catch {
      // cuerpo no JSON: se conserva el mensaje genérico
    }
    throw new ApiError({ message, status: response.status });
  }
  const blob = await response.blob();
  const objectUrl = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = objectUrl;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(objectUrl);
}

export const describeDatasetError = (error: unknown, fallback: string): string => {
  if (error instanceof ApiError) {
    if (error.status === 401) return 'Tu sesión expiró. Vuelve a iniciar sesión.';
    if (error.message) return error.message;
  }
  return error instanceof Error && error.message ? error.message : fallback;
};
