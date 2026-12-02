import { afterEach, describe, expect, it, vi } from 'vitest';
import { apiClient } from './apiClient';
import {
  createResource,
  createVersion,
  decideReview,
  deleteVersionFile,
  downloadVersionFile,
  fetchActiveLibraryLakes,
  getResource,
  getVersion,
  listResources,
  listVersions,
  updateVersion,
  listResourceAudit,
  listResourceReports,
  listReviews,
  publishVersion,
  reportVersion,
  requestReview,
  resolveResourceReport,
  uploadVersionFile,
  withdrawVersion,
} from './library';
import type {
  LibraryResourceInput,
  LibraryVersion,
  LibraryVersionInput,
} from '../types/library';

vi.mock('./apiClient', () => ({
  apiClient: {
    get: vi.fn(),
    post: vi.fn(),
    patch: vi.fn(),
    del: vi.fn(),
    putText: vi.fn(),
    getText: vi.fn(),
  },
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
    ...vi.mocked(apiClient.del).mock.calls,
    ...vi.mocked(apiClient.putText).mock.calls,
    ...vi.mocked(apiClient.getText).mock.calls,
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

  it('sube el archivo como texto crudo con filename y expected_revision', async () => {
    const updated = buildVersion({ revision: 2 });
    vi.mocked(apiClient.putText).mockResolvedValue(updated);

    await expect(
      uploadVersionFile('res/1', 'ver/2', 'protocolo.md', 1, '# Protocolo\n'),
    ).resolves.toBe(updated);
    await uploadVersionFile('res/1', 'ver/2', 'notas.txt', 2, 'Notas');

    expect(apiClient.putText).toHaveBeenNthCalledWith(
      1,
      'library/resources/res%2F1/versions/ver%2F2/file?filename=protocolo.md&expected_revision=1',
      '# Protocolo\n',
      'text/markdown',
      { signal: undefined },
    );
    expect(apiClient.putText).toHaveBeenNthCalledWith(
      2,
      'library/resources/res%2F1/versions/ver%2F2/file?filename=notas.txt&expected_revision=2',
      'Notas',
      'text/plain',
      { signal: undefined },
    );
    expectNoOrganizationHeader();
  });

  it('descarga el archivo como texto', async () => {
    vi.mocked(apiClient.getText).mockResolvedValue('# Protocolo\n');

    await expect(downloadVersionFile('res/1', 'ver/2')).resolves.toBe('# Protocolo\n');

    expect(apiClient.getText).toHaveBeenCalledWith(
      'library/resources/res%2F1/versions/ver%2F2/file',
      { signal: undefined },
    );
  });

  it('borra el archivo y vuelve a pedir la versión para su revisión nueva', async () => {
    const refreshed = buildVersion({ revision: 4, file: null });
    vi.mocked(apiClient.del).mockResolvedValue({});
    vi.mocked(apiClient.get).mockResolvedValue(refreshed);

    await expect(deleteVersionFile('res/1', 'ver/2', 3)).resolves.toBe(refreshed);

    expect(apiClient.del).toHaveBeenCalledWith(
      'library/resources/res%2F1/versions/ver%2F2/file?expected_revision=3',
      { signal: undefined },
    );
    expect(apiClient.get).toHaveBeenCalledWith('library/resources/res%2F1/versions/ver%2F2', {
      signal: undefined,
    });
    expect(vi.mocked(apiClient.del).mock.invocationCallOrder[0]).toBeLessThan(
      vi.mocked(apiClient.get).mock.invocationCallOrder[0],
    );
    expectNoOrganizationHeader();
  });

  it('pide revisión, lista y decide con los cuerpos del contrato y sin X-Organization-ID', async () => {
    vi.mocked(apiClient.post).mockResolvedValue({ id: 'review-1' });
    vi.mocked(apiClient.get).mockResolvedValue({ items: [] });

    await requestReview('res/1', 'ver/2', 2);
    await listReviews('res/1', 'ver/2');
    await decideReview('review/1', {
      expected_revision: 2,
      decision: 'approved',
      reason: '  La ficha y el archivo son consistentes.  ',
    });

    expect(apiClient.post).toHaveBeenNthCalledWith(
      1,
      'library/resources/res%2F1/versions/ver%2F2/reviews',
      { expected_revision: 2 },
      { signal: undefined },
    );
    expect(apiClient.get).toHaveBeenCalledWith(
      'library/resources/res%2F1/versions/ver%2F2/reviews',
      { signal: undefined },
    );
    expect(apiClient.post).toHaveBeenNthCalledWith(
      2,
      'library/reviews/review%2F1/decision',
      {
        expected_revision: 2,
        decision: 'approved',
        reason: 'La ficha y el archivo son consistentes.',
      },
      { signal: undefined },
    );
    expectNoOrganizationHeader();
  });

  it('retira y publica con la revisión esperada y la versión seleccionada', async () => {
    const version = buildVersion({ status: 'published' });
    vi.mocked(apiClient.post).mockResolvedValue(version);

    await expect(withdrawVersion('res-1', 'ver-1', 2)).resolves.toBe(version);
    await expect(publishVersion('res-1', 'ver-1', 3, 'ver-1')).resolves.toBe(version);

    expect(apiClient.post).toHaveBeenNthCalledWith(
      1,
      'library/resources/res-1/versions/ver-1/withdraw',
      { expected_revision: 2 },
      { signal: undefined },
    );
    expect(apiClient.post).toHaveBeenNthCalledWith(
      2,
      'library/resources/res-1/versions/ver-1/publish',
      { expected_revision: 3, expected_selected_version_id: 'ver-1' },
      { signal: undefined },
    );
    expectNoOrganizationHeader();
  });

  it('rechaza decisiones sin motivo o con más de 2000 caracteres sin llamar a la API', async () => {
    await expect(
      decideReview('review-1', { expected_revision: 1, decision: 'rejected', reason: '   ' }),
    ).rejects.toThrow('El motivo de la decisión debe tener entre 1 y 2000 caracteres.');
    await expect(
      decideReview('review-1', {
        expected_revision: 1,
        decision: 'rejected',
        reason: 'x'.repeat(2001),
      }),
    ).rejects.toThrow('El motivo de la decisión debe tener entre 1 y 2000 caracteres.');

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
