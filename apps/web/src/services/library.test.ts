import { afterEach, describe, expect, it, vi } from 'vitest';
import { apiClient } from './apiClient';
import { getActiveOrganizationId } from './executions';
import {
  decideLibraryReviewRequest,
  fetchActiveLibraryLakes,
  getLibraryResource,
  listLibraryResources,
  reviewLibraryVersion,
  submitLibraryVersionForReview,
  type LibraryResource,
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

function buildResource(
  id: string,
  lakeId: string | null = null
): LibraryResource {
  return {
    id,
    owner_organization_id: 'org-1',
    title: `Resource ${id}`,
    resource_type: 'document',
    lake_id: lakeId,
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

  it('envía lake_id y filtra recursos por lake_id', async () => {
    const controller = new AbortController();
    const r1 = buildResource('resource-1', 'lake-panguipulli');
    const r2 = buildResource('resource-2', 'lake-villarrica');

    vi.mocked(getActiveOrganizationId).mockResolvedValue('org-1');
    vi.mocked(apiClient.get).mockResolvedValue([r1, r2]);

    const filtered = await listLibraryResources({
      lakeId: 'lake-panguipulli',
      signal: controller.signal,
    });

    expect(apiClient.get).toHaveBeenCalledWith(
      'library/resources?lake_id=lake-panguipulli',
      {
        headers: { 'X-Organization-ID': 'org-1' },
        signal: controller.signal,
      }
    );
    expect(filtered).toEqual([r1]);
  });

  it('carga páginas de /lakes filtrando activos y propagando AbortSignal', async () => {
    const controller = new AbortController();
    vi.mocked(apiClient.get)
      .mockResolvedValueOnce({
        items: [
          { id: 'lake-1', name: 'Lago Panguipulli', status: 'active' },
          { id: 'lake-2', name: 'Lago Inactivo', status: 'inactive' },
        ],
        page: 1,
        page_size: 2,
        total: 3,
      })
      .mockResolvedValueOnce({
        items: [{ id: 'lake-3', name: 'Lago Villarrica', status: 'active' }],
        page: 2,
        page_size: 2,
        total: 3,
      });

    const lakes = await fetchActiveLibraryLakes(controller.signal);

    expect(apiClient.get).toHaveBeenNthCalledWith(1, 'lakes?page=1&limit=100', {
      signal: controller.signal,
    });
    expect(apiClient.get).toHaveBeenNthCalledWith(2, 'lakes?page=2&limit=100', {
      signal: controller.signal,
    });
    expect(lakes).toEqual([
      { id: 'lake-1', name: 'Lago Panguipulli' },
      { id: 'lake-3', name: 'Lago Villarrica' },
    ]);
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
      buildResource('resource-1'),
      buildResource('resource-2'),
    ]);

    await expect(getLibraryResource('resource-2')).resolves.toEqual(
      buildResource('resource-2')
    );
    await expect(getLibraryResource('hidden')).resolves.toBeNull();
  });

  it('envía una versión a revisión con la organización activa', async () => {
    const reviewRequest = { id: 'review-1' };
    vi.mocked(getActiveOrganizationId).mockResolvedValue('org-1');
    vi.mocked(apiClient.post).mockResolvedValue(reviewRequest);

    await expect(submitLibraryVersionForReview('version-1')).resolves.toBe(
      reviewRequest
    );

    expect(apiClient.post).toHaveBeenCalledWith(
      'library/versions/version-1/review-requests',
      undefined,
      {
        headers: { 'X-Organization-ID': 'org-1' },
        signal: undefined,
      }
    );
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
