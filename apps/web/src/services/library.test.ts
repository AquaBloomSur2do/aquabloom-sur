import { afterEach, describe, expect, it, vi } from 'vitest';
import { apiClient } from './apiClient';
import { getActiveOrganizationId } from './executions';
import {
  getLibraryResource,
  listLibraryResources,
  type LibraryResource,
} from './library';

vi.mock('./apiClient', () => ({
  apiClient: { get: vi.fn() },
}));

vi.mock('./executions', () => ({
  getActiveOrganizationId: vi.fn(),
}));

afterEach(() => {
  vi.clearAllMocks();
});

function resource(id: string): LibraryResource {
  return {
    id,
    owner_organization_id: 'org-1',
    title: `Resource ${id}`,
    resource_type: 'document',
    lake_id: null,
    visibility: 'private',
    created_at: '2026-11-29T00:00:00Z',
    version: null,
  };
}

describe('library service', () => {
  it('consulta recursos enviando la organización activa', async () => {
    vi.mocked(getActiveOrganizationId).mockResolvedValue('org-1');
    vi.mocked(apiClient.get).mockResolvedValue([]);

    await expect(listLibraryResources()).resolves.toEqual([]);

    expect(apiClient.get).toHaveBeenCalledWith('library/resources', {
      headers: { 'X-Organization-ID': 'org-1' },
      signal: undefined,
    });
  });

  it('falla explícitamente si no hay organización activa', async () => {
    vi.mocked(getActiveOrganizationId).mockResolvedValue(null);

    await expect(listLibraryResources()).rejects.toThrow(
      'No se pudo determinar la organización activa.'
    );
    expect(apiClient.get).not.toHaveBeenCalled();
  });

  it('busca el recurso visible solicitado en el listado', async () => {
    vi.mocked(getActiveOrganizationId).mockResolvedValue('org-1');
    vi.mocked(apiClient.get).mockResolvedValue([
      resource('resource-1'),
      resource('resource-2'),
    ]);

    await expect(getLibraryResource('resource-2')).resolves.toEqual(
      resource('resource-2'),
    );
    await expect(getLibraryResource('hidden')).resolves.toBeNull();
  });
});
