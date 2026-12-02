import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('./authSession', () => ({
  getAccessToken: () => 'test-access-token',
  getSession: () => null,
  refreshSession: vi.fn().mockResolvedValue(null),
  setSession: vi.fn(),
  AUTH_BASE_URL: 'http://localhost:8000',
}));

describe('apiClient', () => {
  beforeEach(() => {
    vi.resetModules();
    window.sessionStorage.clear();
    vi.stubEnv('VITE_API_URL', 'http://localhost:8000/api/v1/');
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        headers: { get: () => 'application/json' },
        text: async () => '{}',
      }),
    );
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it('preserves the HTTP protocol and normalizes trailing slashes', async () => {
    const { apiClient } = await import('./apiClient');

    await apiClient.get('lakes');

    expect(fetch).toHaveBeenCalledWith(
      'http://localhost:8000/api/v1/lakes',
      expect.objectContaining({ method: 'GET' }),
    );
  });

  it('publishes a dataset version through the authorized API endpoint', async () => {
    const publishedVersion = {
      id: 'version-1',
      dataset_id: 'dataset-1',
      version_number: 1,
      status: 'published',
      created_at: '2026-10-27T00:00:00Z',
      published_at: '2026-10-29T00:00:00Z',
    };
    vi.mocked(fetch).mockResolvedValue(
      new Response(JSON.stringify(publishedVersion), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    const { apiClient } = await import('./apiClient');

    const result = await apiClient.publishDatasetVersion('version-1');

    expect(fetch).toHaveBeenCalledWith(
      'http://localhost:8000/api/v1/datasets/versions/version-1/publish',
      expect.objectContaining({
        method: 'POST',
        headers: expect.objectContaining({
          Authorization: 'Bearer test-access-token',
        }),
      }),
    );
    expect(vi.mocked(fetch).mock.calls[0]?.[1]?.body).toBeUndefined();
    expect(result).toEqual(publishedVersion);
  });

  it('envía texto crudo sin JSON.stringify y con su Content-Type', async () => {
    const { apiClient } = await import('./apiClient');

    await apiClient.putText('library/x/file?filename=a.md', '# Título\n', 'text/markdown');

    const init = vi.mocked(fetch).mock.calls[0]?.[1];
    expect(init?.method).toBe('PUT');
    expect(init?.body).toBe('# Título\n');
    expect(init?.headers).toMatchObject({
      'Content-Type': 'text/markdown',
      Authorization: 'Bearer test-access-token',
    });
  });

  it('lee la respuesta como texto con getText y mantiene JSON por defecto', async () => {
    vi.mocked(fetch)
      .mockResolvedValueOnce(
        new Response('# Protocolo\n', {
          status: 200,
          headers: { 'Content-Type': 'text/plain; charset=utf-8' },
        }),
      )
      .mockResolvedValueOnce(
        new Response('# Protocolo\n', {
          status: 200,
          headers: { 'Content-Type': 'text/plain; charset=utf-8' },
        }),
      );
    const { apiClient } = await import('./apiClient');

    await expect(apiClient.getText('library/x/file')).resolves.toBe('# Protocolo\n');
    await expect(apiClient.get('library/x/file')).rejects.toMatchObject({
      message: 'La respuesta del servidor no es JSON válido',
    });
    expect(vi.mocked(fetch).mock.calls[0]?.[1]?.headers).toMatchObject({
      'Content-Type': 'application/json',
    });
  });

  it('propaga X-Correlation-ID en las peticiones salientes', async () => {
    const { apiClient } = await import('./apiClient');

    await apiClient.get('lakes', {
      headers: { 'X-Correlation-ID': 'corr-request-1' },
    });

    expect(vi.mocked(fetch).mock.calls[0]?.[1]?.headers).toMatchObject({
      'X-Correlation-ID': 'corr-request-1',
    });
  });

  it('normaliza {error, message} y conserva la correlación de la respuesta', async () => {
    vi.mocked(fetch).mockResolvedValue(
      new Response(JSON.stringify({ error: 'FORBIDDEN', message: 'Sin permiso' }), {
        status: 403,
        headers: {
          'Content-Type': 'application/json',
          'X-Correlation-ID': 'corr-response-403',
        },
      }),
    );
    const { apiClient } = await import('./apiClient');

    await expect(apiClient.get('lakes')).rejects.toMatchObject({
      status: 403,
      code: 'FORBIDDEN',
      message: 'Sin permiso',
      correlationId: 'corr-response-403',
    });
  });

  it('normaliza {detail} como mensaje de error de validación', async () => {
    vi.mocked(fetch).mockResolvedValue(
      new Response(JSON.stringify({ detail: 'Dato inválido' }), {
        status: 422,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    const { apiClient } = await import('./apiClient');

    await expect(apiClient.get('lakes')).rejects.toMatchObject({
      status: 422,
      message: 'Dato inválido',
    });
  });

  it('marca las cancelaciones como isCancelled', async () => {
    vi.mocked(fetch).mockRejectedValue(
      new DOMException('The operation was aborted.', 'AbortError'),
    );
    const { apiClient } = await import('./apiClient');

    await expect(apiClient.get('lakes')).rejects.toMatchObject({
      status: 0,
      isCancelled: true,
    });
  });

  it('marca los fallos de red como isNetworkError', async () => {
    vi.mocked(fetch).mockRejectedValue(new TypeError('Failed to fetch'));
    const { apiClient } = await import('./apiClient');

    await expect(apiClient.get('lakes')).rejects.toMatchObject({
      status: 0,
      isNetworkError: true,
    });
  });

  it('relanza el 401 al resolver la organización activa', async () => {
    const replace = vi.fn();
    const originalLocation = window.location;
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: { pathname: '/dashboard', replace },
    });
    vi.mocked(fetch).mockResolvedValue(
      new Response(JSON.stringify({ detail: 'No autenticado' }), {
        status: 401,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    const { getActiveOrganizationId } = await import('./executions');

    try {
      await expect(getActiveOrganizationId()).rejects.toMatchObject({
        status: 401,
      });
      expect(replace).toHaveBeenCalledWith('/login');
    } finally {
      Object.defineProperty(window, 'location', {
        configurable: true,
        value: originalLocation,
      });
    }
  });

  it('relanza las cancelaciones al resolver la organización activa', async () => {
    vi.mocked(fetch).mockRejectedValue(
      new DOMException('The operation was aborted.', 'AbortError'),
    );
    const controller = new AbortController();
    controller.abort();
    const { getActiveOrganizationId } = await import('./executions');

    await expect(
      getActiveOrganizationId(controller.signal),
    ).rejects.toMatchObject({ isCancelled: true });
  });
});
