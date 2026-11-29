import { getActiveOrganizationId } from './executions';
import { apiClient } from './apiClient';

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
  status: 'draft' | 'submitted' | 'approved' | 'published' | 'withdrawn';
  author: LibraryAuthor;
  license: LibraryLicense | null;
  source: LibrarySource;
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

async function requireActiveOrganizationId(
  signal?: AbortSignal
): Promise<string> {
  const organizationId = await getActiveOrganizationId(signal);
  if (!organizationId) {
    throw new Error('No se pudo determinar la organización activa.');
  }
  return organizationId;
}

export async function listLibraryResources(
  signal?: AbortSignal
): Promise<LibraryResource[]> {
  const organizationId = await requireActiveOrganizationId(signal);

  return apiClient.get<LibraryResource[]>('library/resources', {
    signal,
    headers: { 'X-Organization-ID': organizationId },
  });
}

export async function listLibraryResourceVersions(
  resourceId: string,
  signal?: AbortSignal
): Promise<LibraryVersion[]> {
  const organizationId = await requireActiveOrganizationId(signal);
  return apiClient.get<LibraryVersion[]>(
    `library/resources/${encodeURIComponent(resourceId)}/versions`,
    {
      signal,
      headers: { 'X-Organization-ID': organizationId },
    }
  );
}

export async function getLibraryResource(
  resourceId: string,
  signal?: AbortSignal
): Promise<LibraryResource | null> {
  const resources = await listLibraryResources(signal);
  return resources.find((resource) => resource.id === resourceId) ?? null;
}
