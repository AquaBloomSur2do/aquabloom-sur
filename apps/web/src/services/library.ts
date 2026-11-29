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

export async function listLibraryResources(
  signal?: AbortSignal
): Promise<LibraryResource[]> {
  const organizationId = await getActiveOrganizationId(signal);
  if (!organizationId) {
    throw new Error('No se pudo determinar la organización activa.');
  }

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
