import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// Usa authSession real: cubre el camino 401 → POST /auth/refresh → reintento.
const session = (access: string, refresh: string) => ({
  access_token: access,
  refresh_token: refresh,
  expires_in: 1200,
  mfa_required: false,
  user: { id: 'user-1', email: 'qa@example.org', app_metadata: { role: 'investigador' } },
});

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function authHeader(call: unknown[] | undefined): string | null {
  return new Headers((call?.[1] as RequestInit | undefined)?.headers).get('Authorization');
}

describe('apiClient: renovación de sesión ante 401', () => {
  beforeEach(() => {
    vi.resetModules();
    window.sessionStorage.clear();
    window.sessionStorage.setItem(
      'aquabloom.session',
      JSON.stringify(session('access-viejo', 'refresh-viejo'))
    );
    vi.stubEnv('VITE_API_URL', 'http://localhost:8000/api/v1');
    vi.stubGlobal('fetch', vi.fn());
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it('renueva una vez y reintenta la solicitud con el token nuevo', async () => {
    vi.mocked(fetch)
      .mockResolvedValueOnce(jsonResponse({ message: 'Token vencido.' }, 401))
      .mockResolvedValueOnce(jsonResponse(session('access-nuevo', 'refresh-nuevo')))
      .mockResolvedValueOnce(jsonResponse([{ id: 'lago-1' }]));
    const { apiClient } = await import('./apiClient');
    const auth = await import('./authSession');

    const data = await apiClient.get<Array<{ id: string }>>('lakes');

    expect(data).toEqual([{ id: 'lago-1' }]);
    const calls = vi.mocked(fetch).mock.calls;
    expect(calls).toHaveLength(3);
    expect(calls[0]?.[0]).toBe('http://localhost:8000/api/v1/lakes');
    expect(authHeader(calls[0])).toBe('Bearer access-viejo');
    expect(calls[1]?.[0]).toBe('http://localhost:8000/auth/refresh');
    expect(JSON.parse(String(calls[1]?.[1]?.body))).toEqual({ refresh_token: 'refresh-viejo' });
    expect(calls[2]?.[0]).toBe('http://localhost:8000/api/v1/lakes');
    expect(authHeader(calls[2])).toBe('Bearer access-nuevo');
    expect(auth.getSession()?.refresh_token).toBe('refresh-nuevo');
  });

  it('un corte de red al renovar no cierra la sesión ni redirige al login', async () => {
    const replace = vi.fn();
    vi.stubGlobal('location', { ...window.location, pathname: '/profile', replace });
    vi.mocked(fetch)
      .mockResolvedValueOnce(jsonResponse({ message: 'Token vencido.' }, 401))
      .mockRejectedValueOnce(new TypeError('Failed to fetch'));
    const { apiClient } = await import('./apiClient');
    const auth = await import('./authSession');

    await expect(apiClient.get('lakes')).rejects.toMatchObject({ status: 0 });

    expect(auth.getSession()?.refresh_token).toBe('refresh-viejo');
    expect(window.sessionStorage.getItem('aquabloom.session')).not.toBeNull();
    expect(replace).not.toHaveBeenCalled();
  });

  it.each(['MFA_REQUIRED', 'MFA_NOT_RECENT'])(
    'un 401 con %s no renueva ni cierra la sesión: entrega el error',
    async (code) => {
      const replace = vi.fn();
      vi.stubGlobal('location', { ...window.location, pathname: '/library/r1', replace });
      vi.mocked(fetch).mockResolvedValueOnce(
        jsonResponse(
          {
            error: 'Unauthorized',
            message: 'Esta operación requiere una sesión verificada con segundo factor.',
            details: { code },
          },
          401,
        ),
      );
      const { apiClient, isMfaRequiredError } = await import('./apiClient');
      const auth = await import('./authSession');

      const error = await apiClient.del('library/resources/r1/versions/v1/file').catch((e) => e);

      expect(error).toMatchObject({ status: 401, code });
      expect(isMfaRequiredError(error)).toBe(true);
      expect(fetch).toHaveBeenCalledTimes(1);
      expect(auth.getSession()?.refresh_token).toBe('refresh-viejo');
      expect(window.sessionStorage.getItem('aquabloom.session')).not.toBeNull();
      expect(replace).not.toHaveBeenCalled();
    },
  );

  it('si la API rechaza el refresh (401), cierra la sesión', async () => {
    const replace = vi.fn();
    vi.stubGlobal('location', { ...window.location, pathname: '/profile', replace });
    vi.mocked(fetch)
      .mockResolvedValueOnce(jsonResponse({ message: 'Token vencido.' }, 401))
      .mockResolvedValueOnce(jsonResponse({ message: 'Refresh inválido.' }, 401));
    const { apiClient } = await import('./apiClient');
    const auth = await import('./authSession');

    await expect(apiClient.get('lakes')).rejects.toMatchObject({ status: 401 });

    expect(auth.getSession()).toBeNull();
    expect(window.sessionStorage.getItem('aquabloom.session')).toBeNull();
    expect(replace).toHaveBeenCalledWith('/login');
  });
});
