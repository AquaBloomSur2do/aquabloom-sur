// Mensajes del inicio de sesión (POST /auth/login), compartidos por la vista.
import { AuthRequestError } from './authSession';

export const INVALID_CREDENTIALS_MESSAGE =
  'Credenciales inválidas. Verifica tu correo y contraseña.';

export const MFA_REQUIRED_MESSAGE =
  'Esta cuenta tiene verificación en dos pasos (MFA) activa. El ingreso con verificación en dos pasos aún no está disponible en la web.';

/** Código de error de la API: cuerpo `{error, message, details: {code}}`. */
function apiErrorCode(error: AuthRequestError): string | undefined {
  const code = (error.details as { details?: { code?: unknown } } | undefined)?.details?.code;
  return typeof code === 'string' ? code : undefined;
}

/** Traduce el error de POST /auth/login a un mensaje claro en español. */
export function describeLoginError(error: unknown): string {
  if (!(error instanceof AuthRequestError)) {
    return 'No se pudo iniciar sesión. Inténtalo nuevamente.';
  }
  const reference = error.correlationId ? ` (referencia: ${error.correlationId})` : '';
  switch (error.status) {
    case 0:
      return 'No se pudo contactar el servicio de autenticación. Revisa tu conexión e inténtalo nuevamente.';
    case 401:
      switch (apiErrorCode(error)) {
        case 'MFA_REQUIRED':
          return MFA_REQUIRED_MESSAGE;
        case 'INVALID_SECOND_FACTOR':
          return 'El código de verificación no es válido o ya fue usado.';
        default:
          return INVALID_CREDENTIALS_MESSAGE;
      }
    case 403:
      // Cuenta con MFA o deshabilitada: la API (o AuthContext) ya explica el motivo.
      return error.message;
    case 422:
      return 'Revisa el formato del correo y la contraseña.';
    case 429:
      return 'Demasiados intentos. Espera unos minutos antes de volver a intentarlo.';
    default:
      return error.status >= 500
        ? `Ocurrió un error en el servicio al iniciar sesión${reference}.`
        : `${error.message}${reference}`;
  }
}
