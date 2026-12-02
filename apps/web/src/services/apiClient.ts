import { getAccessToken, getSession, refreshSession, setSession } from './authSession';
import type { DatasetVersionPublication } from '../types/dataset';

// Lightweight fetch-based API client for Vite + TypeScript

const BASE_URL = (import.meta.env.VITE_API_URL ?? 'http://localhost:8000/api/v1')
  .replace(/\/+$/g, '');

type HttpMethod = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';

export interface RequestOptions {
  method?: HttpMethod;
  token?: string;
  headers?: Record<string, string>;
  body?: unknown;
  /** Cuerpo crudo (texto o bytes) que se envía tal cual, sin `JSON.stringify`. */
  rawBody?: string | Blob;
  /** `Content-Type` del cuerpo crudo (por defecto `text/plain`). */
  contentType?: string;
  /** `text`: devuelve la respuesta exitosa como texto, sin exigir JSON. */
  responseType?: 'json' | 'text';
  signal?: AbortSignal;
}

export interface HealthResponse {
  service: string;
  version: string;
  status: 'ok' | 'degraded' | string;
  database: Record<string, unknown>;
}

export interface ApiErrorDetails {
  message: string;
  status: number;
  code?: string;
  details?: unknown;
  correlationId?: string;
  isNetworkError?: boolean;
  isCancelled?: boolean;
}

export class ApiError extends Error {
  status: number;
  code?: string;
  details?: unknown;
  correlationId?: string;
  isNetworkError: boolean;
  isCancelled: boolean;

  constructor(payload: ApiErrorDetails) {
    super(payload.message);
    this.name = 'ApiError';
    this.status = payload.status;
    this.code = payload.code;
    this.details = payload.details;
    this.correlationId = payload.correlationId;
    this.isNetworkError = payload.isNetworkError ?? false;
    this.isCancelled = payload.isCancelled ?? false;
  }
}

export function isRetryableQueryError(error: unknown): boolean {
  if (!(error instanceof ApiError)) {
    return false;
  }
  if (error.isCancelled) {
    return false;
  }
  if (error.isNetworkError || error.code === 'REQUEST_TIMEOUT') {
    return true;
  }
  return [408, 502, 503, 504].includes(error.status);
}

export function getApiErrorCorrelationId(error: unknown): string | null {
  return error instanceof ApiError ? (error.correlationId ?? null) : null;
}

function createApiError(
  code: string,
  message: string,
  status: number,
  overrides: Partial<ApiErrorDetails> = {}
): ApiError {
  return new ApiError({
    message,
    status,
    code,
    details: overrides.details,
    correlationId: overrides.correlationId,
    isNetworkError: overrides.isNetworkError ?? false,
    isCancelled: overrides.isCancelled ?? false,
  });
}

/**
 * Códigos de 401 que NO significan sesión vencida: la sesión es válida, pero la
 * operación exige MFA reciente (`require_recent_mfa`). Renovar el token o cerrar la
 * sesión no lo resuelve, así que el error se entrega tal cual a la pantalla.
 */
export const MFA_ERROR_CODES = ['MFA_REQUIRED', 'MFA_NOT_RECENT'] as const;

export function isMfaRequiredError(error: unknown): boolean {
  return (
    error instanceof ApiError &&
    error.status === 401 &&
    (MFA_ERROR_CODES as readonly string[]).includes(error.code ?? '')
  );
}

/** Lee `{message, details.code}` de una copia del 401 si es un error de MFA. */
async function readMfaError(
  res: Response
): Promise<{ code: string; message: string; details: unknown } | null> {
  try {
    const body = (await res.clone().json()) as {
      message?: unknown;
      details?: { code?: unknown };
    };
    const code = body?.details?.code;
    if (typeof code === 'string' && (MFA_ERROR_CODES as readonly string[]).includes(code)) {
      return {
        code,
        message:
          typeof body.message === 'string'
            ? body.message
            : 'Esta operación requiere verificación en dos pasos reciente.',
        details: body.details,
      };
    }
  } catch {
    // Cuerpo no JSON: se trata como un 401 común.
  }
  return null;
}

function createCorrelationId(): string {
  const cryptoApi = globalThis.crypto;
  if (typeof cryptoApi?.randomUUID === 'function') {
    return cryptoApi.randomUUID();
  }
  return `aquabloom-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

function normalizeDetailMessage(detail: unknown): string | null {
  if (typeof detail === 'string' && detail.trim().length > 0) {
    return detail;
  }
  if (!Array.isArray(detail)) {
    return null;
  }
  const messages = detail
    .map((item) => {
      if (typeof item === 'string') return item;
      if (item && typeof item === 'object' && 'msg' in item) {
        const message = (item as { msg?: unknown }).msg;
        return typeof message === 'string' ? message : null;
      }
      return null;
    })
    .filter((message): message is string => Boolean(message));
  return messages.length > 0 ? messages.join(' ') : null;
}

async function request<T = unknown>(
  path: string,
  options: RequestOptions = {},
  retriedAfterRefresh = false
): Promise<T> {
  const {
    method = 'GET',
    token,
    headers = {},
    body,
    rawBody,
    contentType: rawContentType,
    responseType = 'json',
    signal,
  } = options;
  const url = path.startsWith('http') ? path : `${BASE_URL}/${path.replace(/^\/+/, '')}`;

  const providedCorrelationId =
    headers['X-Correlation-ID'] ??
    headers['x-correlation-id'] ??
    headers['X-Request-ID'];
  const correlationId =
    typeof providedCorrelationId === 'string' &&
    providedCorrelationId.trim().length > 0
      ? providedCorrelationId.trim()
      : createCorrelationId();

  const defaultHeaders: Record<string, string> = {
    'Content-Type':
      rawBody !== undefined ? rawContentType ?? 'text/plain' : 'application/json',
    ...headers,
    'X-Correlation-ID': correlationId,
  };
  delete defaultHeaders['x-correlation-id'];

  // --- S2-044: INYECCIÓN DE TOKEN DINÁMICO (sesión propia, /auth/login) ---
  const activeToken = token ?? getAccessToken();

  if (activeToken) {
    defaultHeaders['Authorization'] = `Bearer ${activeToken}`;
  }
  // ------------------------------------------

  const init: RequestInit = {
    method,
    headers: defaultHeaders,
    signal,
  };

  if (rawBody !== undefined && method !== 'GET') {
    init.body = rawBody;
  } else if (body !== undefined && method !== 'GET') {
    init.body = JSON.stringify(body);
  }

  let res: Response;

  try {
    res = await fetch(url, init);
  } catch (error) {
    if (error instanceof DOMException && error.name === 'TimeoutError') {
      throw createApiError(
        'REQUEST_TIMEOUT',
        'La consulta superó el tiempo de espera',
        0,
        {
          correlationId,
          isNetworkError: true,
          details: error.message,
        }
      );
    }

    if (error instanceof DOMException && error.name === 'AbortError') {
      throw createApiError('REQUEST_CANCELLED', 'La solicitud fue cancelada', 0, {
        correlationId,
        isCancelled: true,
      });
    }

    throw createApiError('NETWORK_ERROR', 'Error de red o servidor no disponible', 0, {
      correlationId,
      isNetworkError: true,
      details: error instanceof Error ? error.message : String(error),
    });
  }

  const responseCorrelationId =
    res.headers.get('x-correlation-id')?.trim() ||
    res.headers.get('x-request-id')?.trim() ||
    correlationId;

  // Un 401 por MFA no es una sesión vencida: no se renueva ni se cierra la sesión.
  if (res.status === 401) {
    const mfaError = await readMfaError(res);
    if (mfaError) {
      throw createApiError(mfaError.code, mfaError.message, 401, {
        correlationId: responseCorrelationId,
        details: mfaError.details,
      });
    }
  }

  // --- S2-044: MANEJO DE REDIRECCIÓN CONTROLADA ---
  if (res.status === 401) {
      // El access token dura minutos: se renueva una vez con el refresh token
      // (rotación en el servidor) y se reintenta la misma solicitud.
      if (!token && !retriedAfterRefresh && activeToken) {
        const renewed = await refreshSession();
        if (renewed) {
          return request<T>(path, options, true);
        }
        // El refresh falló sin que la API lo rechazara (red o 5xx): la sesión
        // sigue guardada, así que no se cierra ni se redirige al login.
        if (getSession()) {
          throw createApiError('NETWORK_ERROR', 'No se pudo renovar la sesión. Inténtalo nuevamente.', 0, {
            correlationId: responseCorrelationId,
            isNetworkError: true,
          });
        }
      }
      setSession(null);

      if (!window.location.pathname.includes('/login')) {
          window.location.replace('/login');
      }
      
      throw createApiError('UNAUTHORIZED', 'Sesión expirada o token inválido.', 401, {
        correlationId: responseCorrelationId,
      });
  }
  // ------------------------------------------------

  if (res.status === 204) {
    return {} as T;
  }

  const contentType = res.headers.get('content-type') ?? '';
  const isJsonResponse = contentType.includes('application/json');

  let responseText: string;

  try {
    responseText = await res.text();
  } catch (error) {
    throw createApiError('RESPONSE_READ_ERROR', 'No se pudo leer la respuesta del servidor', res.status, {
      correlationId: responseCorrelationId,
      details: error instanceof Error ? error.message : String(error),
    });
  }

  if (!res.ok) {
    let parsedErrorBody: unknown;

    if (isJsonResponse && responseText) {
      try {
        const data = JSON.parse(responseText) as Record<string, unknown>;
        parsedErrorBody = data;
        const apiErrorPayload = data as {
          code?: unknown;
          message?: unknown;
          error?: unknown;
          detail?: unknown;
          correlation_id?: unknown;
        };

        const code =
          typeof apiErrorPayload.code === 'string'
            ? apiErrorPayload.code
            : typeof apiErrorPayload.error === 'string'
              ? apiErrorPayload.error
              : undefined;
        const message =
          typeof apiErrorPayload.message === 'string'
            ? apiErrorPayload.message
            : normalizeDetailMessage(apiErrorPayload.detail);
        const payloadCorrelationId =
          typeof apiErrorPayload.correlation_id === 'string'
            ? apiErrorPayload.correlation_id
            : null;

        if (code || message) {
          throw createApiError(
            code ?? `HTTP_ERROR_${res.status}`,
            message ?? 'Error inesperado al consultar la API',
            res.status,
            {
              correlationId: payloadCorrelationId ?? responseCorrelationId,
              details: data,
            }
          );
        }
      } catch (parseError) {
        if (parseError instanceof ApiError) {
          throw parseError;
        }
      }
    }

    throw createApiError(`HTTP_ERROR_${res.status}`, 'Error inesperado al consultar la API', res.status, {
      correlationId: responseCorrelationId,
      details: isJsonResponse
        ? (parsedErrorBody ?? 'La respuesta de error no es un JSON válido')
        : responseText || res.statusText,
    });
  }

  if (responseType === 'text') {
    return responseText as T;
  }

  if (!responseText) {
    return {} as T;
  }

  if (!isJsonResponse) {
    throw createApiError(
      'INVALID_RESPONSE_FORMAT',
      'La respuesta del servidor no es JSON válido',
      res.status,
      {
        correlationId: responseCorrelationId,
        details: responseText,
      }
    );
  }

  try {
    const data = JSON.parse(responseText) as T;
    return data;
  } catch (error) {
    throw createApiError('JSON_PARSE_ERROR', 'No se pudo parsear la respuesta JSON', res.status, {
      correlationId: responseCorrelationId,
      details: error instanceof Error ? error.message : String(error),
    });
  }
}

export const apiClient = {
  request,
  get: <T = unknown>(path: string, opts: Omit<RequestOptions, 'method'> = {}) =>
    request<T>(path, { ...opts, method: 'GET' }),
  post: <T = unknown>(path: string, body?: unknown, opts: Omit<RequestOptions, 'method' | 'body'> = {}) =>
    request<T>(path, { ...opts, method: 'POST', body }),
  put: <T = unknown>(path: string, body?: unknown, opts: Omit<RequestOptions, 'method' | 'body'> = {}) =>
    request<T>(path, { ...opts, method: 'PUT', body }),
  patch: <T = unknown>(path: string, body?: unknown, opts: Omit<RequestOptions, 'method' | 'body'> = {}) =>
    request<T>(path, { ...opts, method: 'PATCH', body }),
  del: <T = unknown>(path: string, opts: Omit<RequestOptions, 'method'> = {}) =>
    request<T>(path, { ...opts, method: 'DELETE' }),
  /** `PUT` con cuerpo de texto crudo (p. ej. `text/markdown`) y respuesta JSON. */
  putText: <T = unknown>(
    path: string,
    text: string,
    contentType: string,
    opts: Omit<RequestOptions, 'method' | 'body' | 'rawBody' | 'contentType'> = {}
  ) => request<T>(path, { ...opts, method: 'PUT', rawBody: text, contentType }),
  /** `GET` cuya respuesta es texto (p. ej. `text/plain; charset=utf-8`). */
  getText: (path: string, opts: Omit<RequestOptions, 'method' | 'responseType'> = {}) =>
    request<string>(path, { ...opts, method: 'GET', responseType: 'text' }),
  getHealth: (): Promise<HealthResponse> => apiClient.get<HealthResponse>('health'),
  publishDatasetVersion: (
    versionId: string
  ): Promise<DatasetVersionPublication> =>
    apiClient.post<DatasetVersionPublication>(
      `datasets/versions/${versionId}/publish`
    ),
};

export default apiClient;
