import { getActiveOrganizationId } from './executions';
import { apiClient } from './apiClient';

export interface LibraryLakeOption {
  id: string;
  name: string;
}

export interface LibraryAuthor {
  status: 'known' | 'unknown';
  name: string | null;
  orcid?: string | null;
}

export interface LibraryLicense {
  spdx_id: string;
  url: string | null;
}

export interface LibrarySource {
  name: string;
  url: string | null;
}

export interface LibraryVersion {
  id: string;
  resource_id: string;
  version: string;
  status: 'draft' | 'submitted' | 'approved' | 'published' | 'withdrawn' | 'changes_requested';
  author: LibraryAuthor;
  license: LibraryLicense | null;
  source: LibrarySource;
  created_at: string;
  review_request?: LibraryReviewRequest | null;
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

export interface LibraryResource {
  id: string;
  owner_organization_id: string;
  title: string;
  resource_type: string;
  lake_id: string | null;
  visibility: 'private' | 'public';
  created_at: string;
  version: LibraryVersion | null;
}

export interface ListLibraryResourcesOptions {
  lakeId?: string;
  signal?: AbortSignal;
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

export async function listLibraryResources(
  options?: AbortSignal | ListLibraryResourcesOptions,
): Promise<LibraryResource[]> {
  const resolvedOptions: ListLibraryResourcesOptions =
    options instanceof AbortSignal ? { signal: options } : (options ?? {});
  const { lakeId, signal } = resolvedOptions;

  const organizationId = await getActiveOrganizationId(signal);
  if (!organizationId) {
    throw new Error('No se pudo determinar la organización activa.');
  }
  const query = lakeId ? `?lake_id=${encodeURIComponent(lakeId)}` : '';
  const resources = await apiClient.get<LibraryResource[]>(
    `library/resources${query}`,
    {
      signal,
      headers: { 'X-Organization-ID': organizationId },
    }
  );

  if (!lakeId) {
    return resources;
  }

  return resources.filter((resource) => resource.lake_id === lakeId);
}

export async function listLibraryResourceVersions(
  resourceId: string,
  signal?: AbortSignal
): Promise<LibraryVersion[]> {
  const organizationId = await getActiveOrganizationId(signal);
  if (!organizationId) {
    throw new Error('No se pudo determinar la organización activa.');
  }
  return apiClient.get<LibraryVersion[]>(
    `library/resources/${encodeURIComponent(resourceId)}/versions`,
    {
      signal,
      headers: { 'X-Organization-ID': organizationId },
    }
  );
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
  const organizationId = await getActiveOrganizationId(signal);
  if (!organizationId) {
    throw new Error('No se pudo determinar la organización activa.');
  }
  return apiClient.post<LibraryReviewRequest>(
    `library/versions/${encodeURIComponent(versionId)}/review-requests`,
    undefined,
    { signal, headers: { 'X-Organization-ID': organizationId } }
  );
}

export async function getLibraryResource(
  resourceId: string,
  signal?: AbortSignal
): Promise<LibraryResource | null> {
  const resources = await listLibraryResources({ signal });
  return resources.find((resource) => resource.id === resourceId) ?? null;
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
  const organizationId = await getActiveOrganizationId(signal);
  if (!organizationId) {
    throw new Error('No se pudo determinar la organización activa.');
  }
  return apiClient.post<LibraryReviewRequest>(
    `library/review-requests/${encodeURIComponent(reviewRequestId)}/decision`,
    { decision: input.decision, reason: trimmedReason },
    { signal, headers: { 'X-Organization-ID': organizationId } }
  );
}
