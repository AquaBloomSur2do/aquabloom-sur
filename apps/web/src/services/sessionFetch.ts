import { getAccessToken, refreshSession } from './authSession';

/** Base de la API versionada: la misma `VITE_API_URL` que usa `apiClient`. */
export const API_V1_BASE_URL = (
  import.meta.env.VITE_API_URL ?? 'http://localhost:8000/api/v1'
).replace(/\/+$/g, '');

/**
 * `fetch` con el token de la sesión actual; si responde 401, renueva la sesión una
 * vez y reintenta. Para respuestas que no son JSON (archivos, imágenes).
 */
export async function fetchWithSession(url: string): Promise<Response> {
  const send = () => {
    const token = getAccessToken();
    return fetch(url, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
  };
  let response = await send();
  if (response.status === 401 && (await refreshSession())) {
    response = await send();
  }
  return response;
}
