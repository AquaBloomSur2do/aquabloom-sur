import { afterEach, describe, expect, it, vi } from 'vitest';
import { apiClient } from './apiClient';
import { getActiveOrganizationId } from './executions';
import {
  decideLibraryReviewRequest,
  getLibraryResource,
  listLibraryResources,
  reviewLibraryVersion,
} from './library';

vi.mock('./apiClient', () => ({
  apiClient: { get: vi.fn(), post: vi.fn() },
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

  it('registra una decisión de revisión con el contrato actual de la API', async () => {
    const reviewResponse = { review_id: 'review-1' };
    vi.mocked(apiClient.post).mockResolvedValue(reviewResponse);

    await expect(
      reviewLibraryVersion('version-1', {
        decision: 'approved',
        reason: '  Revisión completa.  ',
      })
    ).resolves.toBe(reviewResponse);
    expect(apiClient.post).toHaveBeenCalledWith(
      'library/versions/version-1/reviews',
      { decision: 'approved', reason: 'Revisión completa.' },
      { signal: undefined }
    );
    expect(getActiveOrganizationId).not.toHaveBeenCalled();
  });

  it('registra una decisión con el motivo normalizado', async () => {
    const reviewRequest = { id: 'review-1' };
    vi.mocked(getActiveOrganizationId).mockResolvedValue('org-1');
    vi.mocked(apiClient.post).mockResolvedValue(reviewRequest);

    await expect(
      decideLibraryReviewRequest('review-1', {
        decision: 'approved',
        reason: '  Revisión completa.  ',
      })
    ).resolves.toBe(reviewRequest);

    expect(apiClient.post).toHaveBeenCalledWith(
      'library/review-requests/review-1/decision',
      { decision: 'approved', reason: 'Revisión completa.' },
      {
        headers: { 'X-Organization-ID': 'org-1' },
        signal: undefined,
      }
    );
  });

  it('rechaza decisiones sin motivo y no envía la solicitud', async () => {
    await expect(
      decideLibraryReviewRequest('review-1', {
        decision: 'changes_requested',
        reason: '   ',
      })
    ).rejects.toThrow('Debes indicar un motivo para registrar la decisión.');

    expect(getActiveOrganizationId).not.toHaveBeenCalled();
    expect(apiClient.post).not.toHaveBeenCalled();
  });
});
