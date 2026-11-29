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

export interface LibraryVersion {
  id: string;
  resource_id: string;
  version: string;
  status: 'draft' | 'submitted' | 'approved' | 'published' | 'withdrawn';
  author: LibraryAuthor;
  license: LibraryLicense | null;
  created_at: string;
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

interface LakesPage {
  items: unknown[];
  page: number;
  page_size: number;
  total: number;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

function isLibraryAuthor(value: unknown): value is LibraryAuthor {
  return (
    isRecord(value) &&
    (value.status === 'known' || value.status === 'unknown') &&
    (typeof value.name === 'string' || value.name === null) &&
    (value.orcid === undefined ||
      value.orcid === null ||
      typeof value.orcid === 'string')
  );
}

function isLibraryLicense(value: unknown): value is LibraryLicense {
  return (
    isRecord(value) &&
    typeof value.spdx_id === 'string' &&
    (typeof value.url === 'string' || value.url === null)
  );
}

function isLibraryVersionStatus(
  value: unknown,
): value is LibraryVersion['status'] {
  return (
    value === 'draft' ||
    value === 'submitted' ||
    value === 'approved' ||
    value === 'published' ||
    value === 'withdrawn'
  );
}

function isLibraryVersion(value: unknown): value is LibraryVersion {
  return (
    isRecord(value) &&
    typeof value.id === 'string' &&
    typeof value.resource_id === 'string' &&
    typeof value.version === 'string' &&
    isLibraryVersionStatus(value.status) &&
    isLibraryAuthor(value.author) &&
    (value.license === null || isLibraryLicense(value.license)) &&
    typeof value.created_at === 'string'
  );
}

function parseLibraryResource(value: unknown, index: number): LibraryResource {
  if (
    !isRecord(value) ||
    typeof value.id !== 'string' ||
    typeof value.owner_organization_id !== 'string' ||
    typeof value.title !== 'string' ||
    typeof value.resource_type !== 'string' ||
    (typeof value.lake_id !== 'string' && value.lake_id !== null) ||
    (value.visibility !== 'private' && value.visibility !== 'public') ||
    typeof value.created_at !== 'string' ||
    (value.version !== null && !isLibraryVersion(value.version))
  ) {
    throw new Error(
      `El recurso ${index + 1} no contiene los campos requeridos de Biblioteca.`,
    );
  }

  return {
    id: value.id,
    owner_organization_id: value.owner_organization_id,
    title: value.title,
    resource_type: value.resource_type,
    lake_id: value.lake_id,
    visibility: value.visibility,
    created_at: value.created_at,
    version: value.version,
  };
}

async function getRequiredOrganizationId(
  signal?: AbortSignal,
): Promise<string> {
  const organizationId = await getActiveOrganizationId(signal);
  if (!organizationId) {
    throw new Error('No se pudo determinar la organización activa.');
  }
  return organizationId;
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

export async function fetchLibraryResources(
  lakeId: string,
  signal?: AbortSignal,
): Promise<LibraryResource[]> {
  const query = lakeId ? `?lake_id=${encodeURIComponent(lakeId)}` : '';
  const organizationId = await getRequiredOrganizationId(signal);
  const payload = await apiClient.get<unknown>(`library/resources${query}`, {
    signal,
    headers: { 'X-Organization-ID': organizationId },
  });
  const rows = Array.isArray(payload)
    ? payload
    : isRecord(payload) && Array.isArray(payload.items)
      ? payload.items
      : isRecord(payload) && Array.isArray(payload.data)
        ? payload.data
        : null;

  if (rows === null) {
    throw new Error('La respuesta de recursos de Biblioteca no tiene un formato válido.');
  }

  return rows.map(parseLibraryResource);
}

export async function listLibraryResources(
  signal?: AbortSignal
): Promise<LibraryResource[]> {
  const organizationId = await getRequiredOrganizationId(signal);

  return apiClient.get<LibraryResource[]>('library/resources', {
    signal,
    headers: { 'X-Organization-ID': organizationId },
  });
}

export async function getLibraryResource(
  resourceId: string,
  signal?: AbortSignal
): Promise<LibraryResource | null> {
  const resources = await listLibraryResources(signal);
  return resources.find((resource) => resource.id === resourceId) ?? null;
}
