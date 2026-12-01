import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('./authSession', () => ({
  getAccessToken: () => 'test-access-token',
  getSession: () => null,
  refreshSession: vi.fn().mockResolvedValue(null),
  setSession: vi.fn(),
  AUTH_BASE_URL: 'http://localhost:8000',
}));

describe('apiClient retry handling', () => {
  beforeEach(() => {
    vi.resetModules();
    vi.stubEnv('VITE_API_URL', 'http://localhost:8000/api/v1/');
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        headers: { get: () => 'application/json' },
        text: async () => '{}',
      })
    );
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it('envía una referencia de correlación y conserva la recibida', async () => {
    const { apiClient } = await import('./apiClient');

    await apiClient.get('lakes');
    const automaticHeaders = new Headers(
      vi.mocked(fetch).mock.calls[0]?.[1]?.headers
    );
    expect(automaticHeaders.get('X-Correlation-ID')).toBeTruthy();

    await apiClient.get('lakes', {
      headers: { 'X-Correlation-ID': 'corr-manual' },
    });
    const manualHeaders = new Headers(
      vi.mocked(fetch).mock.calls[1]?.[1]?.headers
    );
    expect(manualHeaders.get('X-Correlation-ID')).toBe('corr-manual');
  });

  it('expone la correlación y clasifica fallos temporales como reintentables', async () => {
    vi.mocked(fetch).mockResolvedValue(
      new Response(
        JSON.stringify({
          error: 'service_unavailable',
          message: 'Servicio no disponible',
        }),
        {
          status: 503,
          headers: {
            'Content-Type': 'application/json',
            'X-Correlation-ID': 'corr-503',
          },
        }
      )
    );
    const {
      apiClient,
      ApiError,
      getApiErrorCorrelationId,
      isRetryableQueryError,
    } = await import('./apiClient');

    const request = apiClient.get('executions/job-1');

    await expect(request).rejects.toBeInstanceOf(ApiError);
    await expect(request).rejects.toMatchObject({
      status: 503,
      code: 'service_unavailable',
      message: 'Servicio no disponible',
      correlationId: 'corr-503',
    });

    try {
      await request;
    } catch (error) {
      expect(getApiErrorCorrelationId(error)).toBe('corr-503');
      expect(isRetryableQueryError(error)).toBe(true);
    }
  });

  it('marca errores de red como reintentables y los no temporales como definitivos', async () => {
    const { ApiError, isRetryableQueryError } = await import('./apiClient');

    expect(
      isRetryableQueryError(
        new ApiError({
          message: 'Error de red',
          status: 0,
          code: 'NETWORK_ERROR',
          isNetworkError: true,
        })
      )
    ).toBe(true);
    expect(
      isRetryableQueryError(
        new ApiError({ message: 'Timeout', status: 0, code: 'REQUEST_TIMEOUT' })
      )
    ).toBe(true);
    expect(
      isRetryableQueryError(
        new ApiError({ message: 'No disponible', status: 503 })
      )
    ).toBe(true);
    expect(
      isRetryableQueryError(
        new ApiError({ message: 'No disponible', status: 503, isCancelled: true })
      )
    ).toBe(false);
    for (const status of [401, 403, 404, 422]) {
      expect(
        isRetryableQueryError(new ApiError({ message: 'Definitivo', status }))
      ).toBe(false);
    }
  });

  it('extrae mensajes de error del formato detail de FastAPI', async () => {
    vi.mocked(fetch).mockResolvedValue(
      new Response(
        JSON.stringify({
          detail: [{ msg: 'El campo job_id es inválido' }],
        }),
        {
          status: 422,
          headers: { 'Content-Type': 'application/json' },
        }
      )
    );
    const { apiClient } = await import('./apiClient');

    await expect(apiClient.get('executions/invalid')).rejects.toMatchObject({
      status: 422,
      message: 'El campo job_id es inválido',
    });
  });
});
