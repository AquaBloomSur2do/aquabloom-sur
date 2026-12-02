import { afterEach, describe, expect, it, vi } from 'vitest';
import { apiClient } from './apiClient';
import {
  createResource,
  createVersion,
  decideLibraryReviewRequest,
  fetchActiveLibraryLakes,
  getResource,
  getVersion,
  listResources,
  listVersions,
  updateVersion,
  reviewLibraryVersion,
  listResourceAudit,
  listResourceReports,
  reportVersion,
  resolveResourceReport,
  submitLibraryVersionForReview,
} from './library';
import type {
  LibraryResourceInput,
  LibraryVersion,
  LibraryVersionInput,
} from '../types/library';

vi.mock('./apiClient', () => ({
  apiClient: { get: vi.fn(), post: vi.fn(), patch: vi.fn() },
}));

afterEach(() => {
  vi.clearAllMocks();
});

function buildVersion(overrides: Partial<LibraryVersion> = {}): LibraryVersion {
  return {
    id: 'version-1',
    resource_id: 'resource-1',
    title: 'Protocolo de muestreo',
    author: 'Carla Soto',
    resource_type: 'protocol',
    license: 'CC-BY-4.0',
    source_url: 'https://example.invalid/protocolo',
    lake_id: 'lake-1',
    visibility: 'organization',
    description: '',
    number: 1,
    revision: 1,
    status: 'draft',
    organization_id: 'org-1',
    owner_id: 'user-1',
    selected_version_id: 'version-1',
    published_version_id: null,
    is_official_dataset: false,
    attribution: 'Carla Soto; CC-BY-4.0; versión 1; https://example.invalid/protocolo',
    created_by: 'user-1',
    created_at: '2026-11-11T14:30:00Z',
    published_by: null,
    published_at: null,
    file: null,
    ...overrides,
  };
}

/** Ninguna llamada de biblioteca debe enviar X-Organization-ID. */
function expectNoOrganizationHeader() {
  const calls = [
    ...vi.mocked(apiClient.get).mock.calls,
    ...vi.mocked(apiClient.post).mock.calls,
    ...vi.mocked(apiClient.patch).mock.calls,
  ];
  for (const call of calls) {
    const options = call[call.length - 1] as { headers?: Record<string, string> } | undefined;
    expect(options?.headers?.['X-Organization-ID']).toBeUndefined();
  }
}

describe('library service', () => {
  it('lista recursos con limit y offset por defecto y devuelve {items, total, limit, offset}', async () => {
    const page = { items: [buildVersion()], total: 1, limit: 20, offset: 0 };
    vi.mocked(apiClient.get).mockResolvedValue(page);

    await expect(listResources()).resolves.toEqual(page);

    expect(apiClient.get).toHaveBeenCalledWith('library/resources?limit=20&offset=0', {
      signal: undefined,
    });
    expectNoOrganizationHeader();
  });

  it('envía lake_id, limit y offset al listar, sin filtrar en el navegador', async () => {
    const controller = new AbortController();
    const page = { items: [], total: 0, limit: 5, offset: 10 };
    vi.mocked(apiClient.get).mockResolvedValue(page);

    await expect(listResources(5, 10, 'lake-panguipulli', controller.signal)).resolves.toBe(
      page,
    );

    expect(apiClient.get).toHaveBeenCalledWith(
      'library/resources?limit=5&offset=10&lake_id=lake-panguipulli',
      { signal: controller.signal },
    );
    expectNoOrganizationHeader();
  });

  it('obtiene un recurso por resource_id con encodeURIComponent', async () => {
    const version = buildVersion({ resource_id: 'recurso/1' });
    vi.mocked(apiClient.get).mockResolvedValue(version);

    await expect(getResource('recurso/1')).resolves.toBe(version);

    expect(apiClient.get).toHaveBeenCalledWith('library/resources/recurso%2F1', {
      signal: undefined,
    });
    expectNoOrganizationHeader();
  });

  it('crea un recurso con organization_id en el cuerpo y sin header de organización', async () => {
    const input: LibraryResourceInput = {
      title: 'Protocolo de muestreo',
      author: 'Carla Soto',
      resource_type: 'protocol',
      license: 'CC-BY-4.0',
      source_url: 'https://example.invalid/protocolo',
      lake_id: 'lake-1',
      visibility: 'organization',
      description: 'Registra turbidez y temperatura.',
      organization_id: 'org-1',
    };
    const created = buildVersion();
    vi.mocked(apiClient.post).mockResolvedValue(created);

    await expect(createResource(input)).resolves.toBe(created);

    expect(apiClient.post).toHaveBeenCalledWith('library/resources', input, {
      signal: undefined,
    });
    expectNoOrganizationHeader();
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

  it('lista y obtiene versiones por resource_id y version_id codificados', async () => {
    const list = { items: [buildVersion()] };
    const version = buildVersion({ id: 'ver/2', number: 2 });
    vi.mocked(apiClient.get).mockResolvedValueOnce(list).mockResolvedValueOnce(version);

    await expect(listVersions('res/1')).resolves.toBe(list);
    await expect(getVersion('res/1', 'ver/2')).resolves.toBe(version);

    expect(apiClient.get).toHaveBeenNthCalledWith(1, 'library/resources/res%2F1/versions', {
      signal: undefined,
    });
    expect(apiClient.get).toHaveBeenNthCalledWith(
      2,
      'library/resources/res%2F1/versions/ver%2F2',
      { signal: undefined },
    );
    expectNoOrganizationHeader();
  });

  it('crea una versión y edita la ficha con expected_revision en el cuerpo', async () => {
    const ficha: LibraryVersionInput = {
      title: 'Protocolo de muestreo v2',
      author: null,
      resource_type: 'protocol',
      license: 'CC-BY-4.0',
      source_url: 'https://example.invalid/protocolo-v2',
      lake_id: 'lake-1',
      visibility: 'organization',
      description: '',
    };
    const created = buildVersion({ id: 'version-2', number: 2 });
    const updated = buildVersion({ id: 'version-2', number: 2, revision: 2 });
    vi.mocked(apiClient.post).mockResolvedValue(created);
    vi.mocked(apiClient.patch).mockResolvedValue(updated);

    await expect(createVersion('resource-1', ficha)).resolves.toBe(created);
    await expect(updateVersion('resource-1', 'version-2', ficha, 1)).resolves.toBe(updated);

    expect(apiClient.post).toHaveBeenCalledWith(
      'library/resources/resource-1/versions',
      ficha,
      { signal: undefined },
    );
    expect(apiClient.patch).toHaveBeenCalledWith(
      'library/resources/resource-1/versions/version-2',
      { ...ficha, expected_revision: 1 },
      { signal: undefined },
    );
    expectNoOrganizationHeader();
  });

  it('envía a revisión y decide sin X-Organization-ID', async () => {
    vi.mocked(apiClient.post).mockResolvedValue({ id: 'review-1' });

    await submitLibraryVersionForReview('version-1');
    await decideLibraryReviewRequest('review-1', {
      decision: 'approved',
      reason: '  Revisión completa.  ',
    });

    expect(apiClient.post).toHaveBeenCalledWith(
      'library/versions/version-1/review-requests',
      undefined,
      { signal: undefined },
    );
    expect(apiClient.post).toHaveBeenCalledWith(
      'library/review-requests/review-1/decision',
      { decision: 'approved', reason: 'Revisión completa.' },
      { signal: undefined },
    );
    expectNoOrganizationHeader();
  });

  it('registra una decisión de revisión con el motivo normalizado', async () => {
    const reviewResponse = { review_id: 'review-1' };
    vi.mocked(apiClient.post).mockResolvedValue(reviewResponse);

    await expect(
      reviewLibraryVersion('version-1', {
        decision: 'approved',
        reason: '  Revisión completa.  ',
      }),
    ).resolves.toBe(reviewResponse);
    expect(apiClient.post).toHaveBeenCalledWith(
      'library/versions/version-1/reviews',
      { decision: 'approved', reason: 'Revisión completa.' },
      { signal: undefined },
    );
  });

  it('rechaza decisiones sin motivo y no envía la solicitud', async () => {
    await expect(
      decideLibraryReviewRequest('review-1', {
        decision: 'changes_requested',
        reason: '   ',
      }),
    ).rejects.toThrow('Debes indicar un motivo para registrar la decisión.');

    expect(apiClient.post).not.toHaveBeenCalled();
  });

  it('consulta auditoría y reportes del recurso codificando parámetros y sin X-Organization-ID', async () => {
    const auditPayload = { items: [] };
    const reportsPayload = { items: [] };
    vi.mocked(apiClient.get)
      .mockResolvedValueOnce(auditPayload)
      .mockResolvedValueOnce(reportsPayload);

    await expect(listResourceAudit('res/1')).resolves.toBe(auditPayload);
    expect(apiClient.get).toHaveBeenNthCalledWith(
      1,
      'library/resources/res%2F1/audit',
      { signal: undefined },
    );

    await expect(listResourceReports('res/1')).resolves.toBe(reportsPayload);
    expect(apiClient.get).toHaveBeenNthCalledWith(
      2,
      'library/resources/res%2F1/reports',
      { signal: undefined },
    );

    expectNoOrganizationHeader();
  });

  it('crea y resuelve reportes de versión sin X-Organization-ID', async () => {
    const reportPayload = { id: 'rep-1', status: 'open' };
    const resolvedPayload = { id: 'rep-1', status: 'resolved' };
    vi.mocked(apiClient.post)
      .mockResolvedValueOnce(reportPayload)
      .mockResolvedValueOnce(resolvedPayload);

    await expect(reportVersion('res/1', 'ver/2', 'Dato inconsistente')).resolves.toBe(
      reportPayload,
    );
    expect(apiClient.post).toHaveBeenNthCalledWith(
      1,
      'library/resources/res%2F1/versions/ver%2F2/reports',
      { reason: 'Dato inconsistente' },
      { signal: undefined },
    );

    await expect(resolveResourceReport('rep/3', 'Corregido en v2')).resolves.toBe(
      resolvedPayload,
    );
    expect(apiClient.post).toHaveBeenNthCalledWith(
      2,
      'library/resource-reports/rep%2F3/resolve',
      { reason: 'Corregido en v2' },
      { signal: undefined },
    );

    expectNoOrganizationHeader();
  });
});
