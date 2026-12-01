// Reglas y mensajes del registro (POST /auth/register), compartidos por la vista.
import { AuthRequestError } from './authSession';

// Mismas reglas que la API (RegisterInput en apps/api/app/domains/identity/schemas_auth.py).
export const PASSWORD_MIN_LENGTH = 15;
const PASSWORD_MAX_LENGTH = 256;
const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export type RegisterField = 'fullName' | 'email' | 'password' | 'confirmPassword';
type Field = RegisterField;
export type FieldErrors = Partial<Record<Field, string>>;

export const FIELD_IDS: Record<Field, string> = {
  fullName: 'register-full-name',
  email: 'register-email',
  password: 'register-password',
  confirmPassword: 'register-confirm-password',
};

export function validateRegistration(values: Record<Field, string>): FieldErrors {
  const errors: FieldErrors = {};
  if (!values.fullName.trim()) {
    errors.fullName = 'Ingresa tu nombre completo.';
  } else if (values.fullName.trim().length > 200) {
    errors.fullName = 'El nombre no puede superar 200 caracteres.';
  }
  if (!EMAIL_PATTERN.test(values.email.trim())) {
    errors.email = 'Ingresa un correo electrónico válido, por ejemplo nombre@institucion.cl.';
  }
  if (values.password.length < PASSWORD_MIN_LENGTH) {
    errors.password = `La contraseña debe tener al menos ${PASSWORD_MIN_LENGTH} caracteres.`;
  } else if (values.password.length > PASSWORD_MAX_LENGTH) {
    errors.password = `La contraseña no puede superar ${PASSWORD_MAX_LENGTH} caracteres.`;
  }
  if (!values.confirmPassword) {
    errors.confirmPassword = 'Repite la contraseña para confirmarla.';
  } else if (values.confirmPassword !== values.password) {
    errors.confirmPassword = 'Las contraseñas no coinciden.';
  }
  return errors;
}

function validationDetailMessage(details: unknown): string | null {
  const items = (details as { details?: Array<{ msg?: unknown }> } | undefined)?.details;
  if (!Array.isArray(items)) return null;
  const first = items.find((item) => typeof item?.msg === 'string');
  return typeof first?.msg === 'string' ? first.msg.replace(/^Value error,\s*/i, '') : null;
}

/** Traduce la respuesta de POST /auth/register a un mensaje claro en español. */
export function describeRegisterError(error: unknown): string {
  if (!(error instanceof AuthRequestError)) {
    return 'No se pudo crear la cuenta. Inténtalo nuevamente.';
  }
  const reference = error.correlationId ? ` (referencia: ${error.correlationId})` : '';
  switch (error.status) {
    case 0:
      return 'No se pudo contactar el servicio. Revisa tu conexión e inténtalo nuevamente.';
    case 403:
      return 'El registro público está deshabilitado. Solicita una cuenta al equipo administrador.';
    case 409:
      return 'No se pudo crear la cuenta con ese correo. Si ya tienes una, inicia sesión.';
    case 422:
      return validationDetailMessage(error.details) ?? error.message;
    case 429:
      return 'Demasiados intentos. Espera unos minutos antes de volver a intentarlo.';
    default:
      return error.status >= 500
        ? `Ocurrió un error en el servicio al crear la cuenta${reference}.`
        : `${error.message}${reference}`;
  }
}
