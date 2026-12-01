import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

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

describe('authSession (autenticación propia /auth/*)', () => {
  beforeEach(() => {
    vi.resetModules();
    window.sessionStorage.clear();
    vi.stubEnv('VITE_API_URL', 'http://localhost:8000/api/v1');
    vi.stubGlobal('fetch', vi.fn());
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it('inicia sesión en /auth/login (raíz del servicio) y guarda los tokens', async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse(session('access-1', 'refresh-1')));
    const auth = await import('./authSession');

    await auth.loginWithPassword('  QA@Example.org ', 'secreto');

    expect(fetch).toHaveBeenCalledWith(
      'http://localhost:8000/auth/login',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ email: 'qa@example.org', password: 'secreto' }),
      })
    );
    expect(auth.getAccessToken()).toBe('access-1');
    expect(JSON.parse(window.sessionStorage.getItem('aquabloom.session') ?? '{}').refresh_token).toBe(
      'refresh-1'
    );
  });

  it('propaga el mensaje del servidor cuando las credenciales son inválidas', async () => {
    vi.mocked(fetch).mockResolvedValue(
      jsonResponse({ error: 'HTTP Error', message: 'Correo o contraseña incorrectos.' }, 401)
    );
    const auth = await import('./authSession');

    await expect(auth.loginWithPassword('qa@example.org', 'mala')).rejects.toMatchObject({
      status: 401,
      message: 'Correo o contraseña incorrectos.',
    });
    expect(auth.getAccessToken()).toBeNull();
  });

  it('rota el refresh token con una sola petición aunque haya renovaciones concurrentes', async () => {
    window.sessionStorage.setItem('aquabloom.session', JSON.stringify(session('old', 'refresh-old')));
    vi.mocked(fetch).mockResolvedValue(jsonResponse(session('access-2', 'refresh-2')));
    const auth = await import('./authSession');

    const [first, second] = await Promise.all([auth.refreshSession(), auth.refreshSession()]);

    expect(fetch).toHaveBeenCalledTimes(1);
    expect(fetch).toHaveBeenCalledWith(
      'http://localhost:8000/auth/refresh',
      expect.objectContaining({ body: JSON.stringify({ refresh_token: 'refresh-old' }) })
    );
    expect(first?.access_token).toBe('access-2');
    expect(second?.access_token).toBe('access-2');
    expect(auth.getSession()?.refresh_token).toBe('refresh-2');
  });

  it('descarta la sesión si el servidor rechaza la renovación', async () => {
    window.sessionStorage.setItem('aquabloom.session', JSON.stringify(session('old', 'revoked')));
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ message: 'Sesión inválida.' }, 401));
    const auth = await import('./authSession');

    await expect(auth.refreshSession()).resolves.toBeNull();
    expect(auth.getSession()).toBeNull();
    expect(window.sessionStorage.getItem('aquabloom.session')).toBeNull();
  });

  it('revoca la sesión en /auth/logout con el access token vigente', async () => {
    window.sessionStorage.setItem('aquabloom.session', JSON.stringify(session('access-3', 'refresh-3')));
    vi.mocked(fetch).mockResolvedValue(new Response(null, { status: 204 }));
    const auth = await import('./authSession');

    await auth.logoutSession();

    expect(fetch).toHaveBeenCalledWith(
      'http://localhost:8000/auth/logout',
      expect.objectContaining({
        method: 'POST',
        headers: expect.objectContaining({ Authorization: 'Bearer access-3' }),
      })
    );
    expect(auth.getSession()).toBeNull();
  });
});
