// Sesión propia de AquaBloom (POST /auth/login, /auth/refresh, /auth/logout).
// Sustituye a Supabase Auth: los tokens los emite la API y se validan contra
// sesiones revocables en PostgreSQL. Se guardan en sessionStorage (se borran
// al cerrar la pestaña) y nunca contienen secretos del servidor.

export interface SessionUser {
  id: string;
  email: string | null;
  app_metadata: { role?: string; auth_provider?: string };
}

export interface AuthSession {
  access_token: string;
  refresh_token: string;
  expires_in: number;
  mfa_required: boolean;
  user: SessionUser;
}

const STORAGE_KEY = 'aquabloom.session';

const API_BASE_URL = (import.meta.env.VITE_API_URL ?? 'http://localhost:8000/api/v1').replace(
  /\/+$/g,
  ''
);

// Las rutas de identidad viven en la raíz del servicio (/auth/*), no en /api/v1.
export const AUTH_BASE_URL = API_BASE_URL.replace(/\/api\/v1$/, '');

let currentSession: AuthSession | null = readStoredSession();
let refreshInFlight: Promise<AuthSession | null> | null = null;

function readStoredSession(): AuthSession | null {
  try {
    const raw = window.sessionStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<AuthSession>;
    if (typeof parsed.access_token !== 'string' || typeof parsed.refresh_token !== 'string') {
      return null;
    }
    return parsed as AuthSession;
  } catch {
    return null;
  }
}

export function getSession(): AuthSession | null {
  return currentSession;
}

export function getAccessToken(): string | null {
  return currentSession?.access_token ?? null;
}

export function setSession(session: AuthSession | null): void {
  currentSession = session;
  try {
    if (session) {
      window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify(session));
    } else {
      window.sessionStorage.removeItem(STORAGE_KEY);
    }
  } catch {
    // Sin sessionStorage la sesión vive solo en memoria.
  }
}

export class AuthRequestError extends Error {
  status: number;
  /** Cuerpo de error de la API ({error, message, details}) si existe. */
  details?: unknown;
  correlationId?: string;

  constructor(message: string, status: number, details?: unknown, correlationId?: string) {
    super(message);
    this.name = 'AuthRequestError';
    this.status = status;
    this.details = details;
    this.correlationId = correlationId;
  }
}

async function postAuth<T>(path: string, body?: unknown, accessToken?: string): Promise<T> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' };
  if (accessToken) headers.Authorization = `Bearer ${accessToken}`;
  let response: Response;
  try {
    response = await fetch(`${AUTH_BASE_URL}${path}`, {
      method: 'POST',
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new AuthRequestError('No se pudo contactar el servicio de autenticación.', 0);
  }
  if (response.status === 204) return undefined as T;
  const payload = (await response.json().catch(() => null)) as
    | (T & { message?: string })
    | null;
  if (!response.ok) {
    throw new AuthRequestError(
      payload?.message ?? 'No se pudo completar la autenticación.',
      response.status,
      payload ?? undefined,
      response.headers.get('X-Correlation-ID') ?? undefined
    );
  }
  return payload as T;
}

export async function loginWithPassword(
  email: string,
  password: string,
  secondFactor?: string
): Promise<AuthSession> {
  const session = await postAuth<AuthSession>('/auth/login', {
    email: email.trim().toLowerCase(),
    password,
    ...(secondFactor ? { second_factor: secondFactor } : {}),
  });
  setSession(session);
  return session;
}

export interface RegisterInput {
  fullName: string;
  email: string;
  password: string;
}

/** Crea la cuenta (POST /auth/register) e inicia sesión con la respuesta. */
export async function registerAccount({ fullName, email, password }: RegisterInput): Promise<AuthSession> {
  const session = await postAuth<AuthSession>('/auth/register', {
    full_name: fullName.trim(),
    email: email.trim().toLowerCase(),
    password,
  });
  setSession(session);
  return session;
}

/** Rota el refresh token; una sola renovación concurrente por pestaña. */
export function refreshSession(): Promise<AuthSession | null> {
  const refreshToken = currentSession?.refresh_token;
  if (!refreshToken) return Promise.resolve(null);
  if (!refreshInFlight) {
    refreshInFlight = postAuth<AuthSession>('/auth/refresh', { refresh_token: refreshToken })
      .then((session) => {
        setSession(session);
        return session;
      })
      .catch((error: unknown) => {
        // Solo un rechazo de la API (4xx: refresh vencido, revocado o reutilizado)
        // cierra la sesión. Un corte de red o un 5xx la conservan para reintentar.
        if (error instanceof AuthRequestError && error.status >= 400 && error.status < 500) {
          setSession(null);
        }
        return null;
      })
      .finally(() => {
        refreshInFlight = null;
      });
  }
  return refreshInFlight;
}

export async function logoutSession(): Promise<void> {
  const token = getAccessToken();
  setSession(null);
  if (token) {
    await postAuth<void>('/auth/logout', undefined, token).catch(() => undefined);
  }
}
