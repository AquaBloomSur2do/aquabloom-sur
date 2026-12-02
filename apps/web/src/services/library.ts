import { apiClient } from './apiClient';
import type {
  LibraryResourceInput,
  LibraryResourceList,
  LibraryVersion,
  LibraryVersionEdit,
  LibraryVersionInput,
  LibraryVersionList,
} from '../types/library';

// Ninguna llamada de biblioteca envía `X-Organization-ID`: la organización va en el
// cuerpo del alta (`organization_id`) y la visibilidad la decide la API con las
// membresías del usuario.

export interface LibraryLakeOption {
  id: string;
  name: string;
}

export type LibraryReviewDecision = 'approved' | 'changes_requested';

export type LibraryReviewRequestStatus = 'submitted' | LibraryReviewDecision;

export interface LibraryReviewRequest {
  id: string;
  resource_version_id: string;
  organization_id: string;
  author_id: string;
  status: LibraryReviewRequestStatus;
  decision: LibraryReviewDecision | null;
  reason: string | null;
  submitted_at: string;
  decided_by: string | null;
  decided_at: string | null;
}

export interface LibraryReviewDecisionInput {
  decision: LibraryReviewDecision;
  reason: string;
}

export interface LibraryVersionReviewResponse {
  review_id: string;
  version_id: string;
  reviewer_id: string;
  decision: LibraryReviewDecision;
  reason: string;
  previous_status: 'submitted';
  resulting_status: 'approved' | 'draft';
  reviewed_at: string;
}

interface LakesPage {
  items: unknown[];
  page: number;
  page_size: number;
  total: number;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

function parseLakesPage(payload: unknown): LakesPage {
  if (
    !isRecord(payload) ||
    !Array.isArray(payload.items) ||
    typeof payload.page !== 'number' ||
    typeof payload.page_size !== 'number' ||
    typeof payload.total !== 'number' ||
    payload.page < 1 ||
    payload.page_size < 1 ||
    payload.total < 0
  ) {
    throw new Error('La respuesta paginada de lagos no tiene un formato válido.');
  }

  return {
    items: payload.items,
    page: payload.page,
    page_size: payload.page_size,
    total: payload.total,
  };
}

function parseLakeOption(value: unknown): LibraryLakeOption & { status: string } {
  if (
    !isRecord(value) ||
    typeof value.id !== 'string' ||
    typeof value.name !== 'string' ||
    typeof value.status !== 'string'
  ) {
    throw new Error('Un lago no contiene los campos requeridos para el filtro.');
  }

  return {
    id: value.id,
    name: value.name,
    status: value.status.trim().toLowerCase(),
  };
}

export async function fetchActiveLibraryLakes(
  signal?: AbortSignal,
): Promise<LibraryLakeOption[]> {
  const firstPage = parseLakesPage(
    await apiClient.get<unknown>('lakes?page=1&limit=100', { signal }),
  );
  const pageCount = Math.ceil(firstPage.total / firstPage.page_size);
  const remainingPages = await Promise.all(
    Array.from({ length: Math.max(0, pageCount - 1) }, (_, index) =>
      apiClient
        .get<unknown>(`lakes?page=${index + 2}&limit=100`, { signal })
        .then(parseLakesPage),
    ),
  );
  const pages = [firstPage, ...remainingPages];
  const rows = pages.flatMap((page) => page.items);

  if (rows.length < firstPage.total) {
    throw new Error('No se pudieron cargar todas las páginas de lagos.');
  }

  return rows
    .map(parseLakeOption)
    .filter((lake) => lake.status === 'active')
    .map(({ id, name }) => ({ id, name }));
}

export const LIBRARY_PAGE_SIZE = 20;

/** `GET /library/resources`: versiones visibles por recurso, paginadas. */
export async function listResources(
  limit = LIBRARY_PAGE_SIZE,
  offset = 0,
  lakeId?: string,
  signal?: AbortSignal,
): Promise<LibraryResourceList> {
  const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  if (lakeId) {
    params.set('lake_id', lakeId);
  }
  return apiClient.get<LibraryResourceList>(`library/resources?${params.toString()}`, {
    signal,
  });
}

/** `GET /library/resources/{resource_id}`: versión seleccionada o publicada visible. */
export async function getResource(
  resourceId: string,
  signal?: AbortSignal,
): Promise<LibraryVersion> {
  return apiClient.get<LibraryVersion>(
    `library/resources/${encodeURIComponent(resourceId)}`,
    { signal },
  );
}

/** `POST /library/resources`: crea el recurso y su versión 1 en borrador. */
export async function createResource(
  input: LibraryResourceInput,
  signal?: AbortSignal,
): Promise<LibraryVersion> {
  return apiClient.post<LibraryVersion>('library/resources', input, { signal });
}

function versionsPath(resourceId: string): string {
  return `library/resources/${encodeURIComponent(resourceId)}/versions`;
}

function versionPath(resourceId: string, versionId: string): string {
  return `${versionsPath(resourceId)}/${encodeURIComponent(versionId)}`;
}

/** `GET .../versions`: versiones visibles del recurso, de la más nueva a la más antigua. */
export async function listVersions(
  resourceId: string,
  signal?: AbortSignal,
): Promise<LibraryVersionList> {
  return apiClient.get<LibraryVersionList>(versionsPath(resourceId), { signal });
}

/** `POST .../versions`: crea una versión en borrador y la deja seleccionada. */
export async function createVersion(
  resourceId: string,
  input: LibraryVersionInput,
  signal?: AbortSignal,
): Promise<LibraryVersion> {
  return apiClient.post<LibraryVersion>(versionsPath(resourceId), input, { signal });
}

/** `GET .../versions/{version_id}`: una versión visible del recurso. */
export async function getVersion(
  resourceId: string,
  versionId: string,
  signal?: AbortSignal,
): Promise<LibraryVersion> {
  return apiClient.get<LibraryVersion>(versionPath(resourceId, versionId), { signal });
}

/**
 * `PATCH .../versions/{version_id}`: edita la ficha de una versión en `draft` o
 * `rejected`. Si otra persona la cambió antes, la API responde 409 (revisión obsoleta).
 */
export async function updateVersion(
  resourceId: string,
  versionId: string,
  ficha: LibraryVersionInput,
  expectedRevision: number,
  signal?: AbortSignal,
): Promise<LibraryVersion> {
  const body: LibraryVersionEdit = { ...ficha, expected_revision: expectedRevision };
  return apiClient.patch<LibraryVersion>(versionPath(resourceId, versionId), body, {
    signal,
  });
}

function versionFilePath(resourceId: string, versionId: string): string {
  return `${versionPath(resourceId, versionId)}/file`;
}

/** Tipo del cuerpo según la extensión: `.txt` → `text/plain`; si no, `text/markdown`. */
function fileContentType(filename: string): string {
  return filename.toLowerCase().endsWith('.txt') ? 'text/plain' : 'text/markdown';
}

/**
 * `PUT .../file`: sube (o reemplaza) el `.md`/`.txt` de una versión en `draft` o
 * `rejected`. El cuerpo va crudo, sin JSON. Devuelve la versión con la revisión nueva.
 */
export async function uploadVersionFile(
  resourceId: string,
  versionId: string,
  filename: string,
  expectedRevision: number,
  markdown: string,
  signal?: AbortSignal,
): Promise<LibraryVersion> {
  const params = new URLSearchParams({
    filename,
    expected_revision: String(expectedRevision),
  });
  return apiClient.putText<LibraryVersion>(
    `${versionFilePath(resourceId, versionId)}?${params.toString()}`,
    markdown,
    fileContentType(filename),
    { signal },
  );
}

/** `GET .../file`: el texto del archivo (`text/plain; charset=utf-8`). */
export async function downloadVersionFile(
  resourceId: string,
  versionId: string,
  signal?: AbortSignal,
): Promise<string> {
  return apiClient.getText(versionFilePath(resourceId, versionId), { signal });
}

/**
 * `DELETE .../file`: borra el archivo (204). Como la revisión cambia, vuelve a pedir
 * la versión y la devuelve con su revisión nueva.
 */
export async function deleteVersionFile(
  resourceId: string,
  versionId: string,
  expectedRevision: number,
  signal?: AbortSignal,
): Promise<LibraryVersion> {
  const params = new URLSearchParams({ expected_revision: String(expectedRevision) });
  await apiClient.del(`${versionFilePath(resourceId, versionId)}?${params.toString()}`, {
    signal,
  });
  return getVersion(resourceId, versionId, signal);
}

export async function reviewLibraryVersion(
  versionId: string,
  input: LibraryReviewDecisionInput,
  signal?: AbortSignal
): Promise<LibraryVersionReviewResponse> {
  const trimmedReason = input.reason.trim();
  if (trimmedReason === '') {
    throw new Error('Debes indicar un motivo para registrar la decisión.');
  }
  return apiClient.post<LibraryVersionReviewResponse>(
    `library/versions/${encodeURIComponent(versionId)}/reviews`,
    { decision: input.decision, reason: trimmedReason },
    { signal }
  );
}

export async function submitLibraryVersionForReview(
  versionId: string,
  signal?: AbortSignal
): Promise<LibraryReviewRequest> {
  return apiClient.post<LibraryReviewRequest>(
    `library/versions/${encodeURIComponent(versionId)}/review-requests`,
    undefined,
    { signal }
  );
}

export async function decideLibraryReviewRequest(
  reviewRequestId: string,
  input: LibraryReviewDecisionInput,
  signal?: AbortSignal
): Promise<LibraryReviewRequest> {
  const trimmedReason = input.reason.trim();
  if (trimmedReason === '') {
    throw new Error('Debes indicar un motivo para registrar la decisión.');
  }
  return apiClient.post<LibraryReviewRequest>(
    `library/review-requests/${encodeURIComponent(reviewRequestId)}/decision`,
    { decision: input.decision, reason: trimmedReason },
    { signal }
  );
}

import type {
  LibraryAuditEvent,
  LibraryAuditList,
  LibraryResourceReport,
  LibraryResourceReportList,
} from '../types/library';

export type {
  LibraryAuditEvent,
  LibraryAuditList,
  LibraryResourceReport,
  LibraryResourceReportList,
};

/** `GET /library/resources/{resource_id}/audit`: historial de auditoría (solo admin). */
export async function listResourceAudit(
  resourceId: string,
  signal?: AbortSignal,
): Promise<LibraryAuditList> {
  return apiClient.get<LibraryAuditList>(
    `library/resources/${encodeURIComponent(resourceId)}/audit`,
    { signal },
  );
}

/** `POST /library/resources/{resource_id}/versions/{version_id}/reports`: reporta versión publicada. */
export async function reportVersion(
  resourceId: string,
  versionId: string,
  reason: string,
  signal?: AbortSignal,
): Promise<LibraryResourceReport> {
  return apiClient.post<LibraryResourceReport>(
    `library/resources/${encodeURIComponent(resourceId)}/versions/${encodeURIComponent(versionId)}/reports`,
    { reason },
    { signal },
  );
}

/** `GET /library/resources/{resource_id}/reports`: lista reportes del recurso (solo admin). */
export async function listResourceReports(
  resourceId: string,
  signal?: AbortSignal,
): Promise<LibraryResourceReportList> {
  return apiClient.get<LibraryResourceReportList>(
    `library/resources/${encodeURIComponent(resourceId)}/reports`,
    { signal },
  );
}

/** `POST /library/resource-reports/{report_id}/resolve`: resuelve un reporte abierto (admin + MFA). */
export async function resolveResourceReport(
  reportId: string,
  reason: string,
  signal?: AbortSignal,
): Promise<LibraryResourceReport> {
  return apiClient.post<LibraryResourceReport>(
    `library/resource-reports/${encodeURIComponent(reportId)}/resolve`,
    { reason },
    { signal },
  );
}
