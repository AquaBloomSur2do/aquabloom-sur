import { afterEach, describe, expect, it, vi } from 'vitest';
import { apiClient } from './apiClient';
import { getActiveOrganizationId } from './executions';
import {
  getLibraryResource,
  listLibraryResourceVersions,
  listLibraryResources,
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
      { id: 'resource-1' },
      { id: 'resource-2' },
    ]);

    await expect(getLibraryResource('resource-2')).resolves.toEqual({
      id: 'resource-2',
    });
    await expect(getLibraryResource('hidden')).resolves.toBeNull();
  });

  it('consulta las versiones del recurso enviando la organización activa', async () => {
    vi.mocked(getActiveOrganizationId).mockResolvedValue('org-1');
    vi.mocked(apiClient.get).mockResolvedValue([]);

    await expect(listLibraryResourceVersions('resource-1')).resolves.toEqual([]);

    expect(apiClient.get).toHaveBeenCalledWith(
      'library/resources/resource-1/versions',
      {
        headers: { 'X-Organization-ID': 'org-1' },
        signal: undefined,
      }
    );
  });

  it('no consulta versiones si no hay organización activa', async () => {
    vi.mocked(getActiveOrganizationId).mockResolvedValue(null);

    await expect(listLibraryResourceVersions('resource-1')).rejects.toThrow(
      'No se pudo determinar la organización activa.'
    );
    expect(apiClient.get).not.toHaveBeenCalled();
  });
});
