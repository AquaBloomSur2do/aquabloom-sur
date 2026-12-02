import { useState } from 'react';
import type { FormEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useAuth } from '../contexts/useAuth';
import {
  FIELD_IDS,
  PASSWORD_MIN_LENGTH,
  describeRegisterError,
  validateRegistration,
  type FieldErrors,
  type RegisterField as Field,
} from '../services/registration';

export const Register = () => {
  const [values, setValues] = useState<Record<Field, string>>({
    fullName: '',
    email: '',
    password: '',
    confirmPassword: '',
  });
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isRegistered, setIsRegistered] = useState(false);
  const navigate = useNavigate();
  const { register } = useAuth();

  const update = (field: Field) => (event: React.ChangeEvent<HTMLInputElement>) => {
    setValues((current) => ({ ...current, [field]: event.target.value }));
    if (fieldErrors[field]) {
      setFieldErrors((current) => ({ ...current, [field]: undefined }));
    }
  };

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setFormError(null);
    const errors = validateRegistration(values);
    setFieldErrors(errors);
    const firstInvalid = (Object.keys(FIELD_IDS) as Field[]).find((field) => errors[field]);
    if (firstInvalid) {
      document.getElementById(FIELD_IDS[firstInvalid])?.focus();
      return;
    }

    setIsSubmitting(true);
    try {
      await register({
        fullName: values.fullName,
        email: values.email,
        password: values.password,
      });
      setIsRegistered(true);
      navigate('/dashboard', { replace: true });
    } catch (registerError) {
      setFormError(describeRegisterError(registerError));
    } finally {
      setIsSubmitting(false);
    }
  };

  const describedBy = (field: Field, hintId?: string) =>
    [hintId, fieldErrors[field] ? `${FIELD_IDS[field]}-error` : null].filter(Boolean).join(' ') ||
    undefined;

  const renderField = (
    field: Field,
    label: string,
    input: { type: string; autoComplete: string; placeholder?: string },
    hint?: string
  ) => {
    const hintId = hint ? `${FIELD_IDS[field]}-hint` : undefined;
    return (
      <div className="login-label">
        <label htmlFor={FIELD_IDS[field]}>{label}</label>
        {hint && (
          <p id={hintId} className="register-hint">
            {hint}
          </p>
        )}
        <input
          id={FIELD_IDS[field]}
          name={field}
          type={input.type}
          autoComplete={input.autoComplete}
          placeholder={input.placeholder}
          value={values[field]}
          onChange={update(field)}
          required
          disabled={isSubmitting}
          aria-invalid={Boolean(fieldErrors[field])}
          aria-describedby={describedBy(field, hintId)}
        />
        {fieldErrors[field] && (
          <p id={`${FIELD_IDS[field]}-error`} className="register-field-error">
            {fieldErrors[field]}
          </p>
        )}
      </div>
    );
  };

  return (
    <section className="login-page register-page">
      <div className="login-card">
        <div className="login-heading">
          <span className="login-icon" aria-hidden="true">
            <svg viewBox="0 0 32 32" fill="none">
              <path d="M16 3C12 9 7 14.2 7 20a9 9 0 0 0 18 0c0-5.8-5-11-9-17Z" />
              <path d="M11 20a5 5 0 0 0 5 5" />
            </svg>
          </span>
          <p className="login-eyebrow">Plataforma científica</p>
          <h1>AquaBloom Sur</h1>
          <h2>Crear cuenta</h2>
          <p className="login-intro">
            Regístrate para consultar el catálogo de lagos. Un administrador asignará tu
            organización y permisos.
          </p>
        </div>

        <form onSubmit={handleSubmit} className="login-form" noValidate>
          {renderField('fullName', 'Nombre completo', {
            type: 'text',
            autoComplete: 'name',
            placeholder: 'Nombre y apellido',
          })}
          {renderField('email', 'Correo electrónico', {
            type: 'email',
            autoComplete: 'email',
            placeholder: 'tu@correo.cl',
          })}
          {renderField(
            'password',
            'Contraseña',
            { type: 'password', autoComplete: 'new-password' },
            `Mínimo ${PASSWORD_MIN_LENGTH} caracteres. Usa una frase fácil de recordar y difícil de adivinar.`
          )}
          {renderField('confirmPassword', 'Confirmar contraseña', {
            type: 'password',
            autoComplete: 'new-password',
          })}

          {formError && (
            <p id="register-error" role="alert" className="login-error">
              {formError}
            </p>
          )}
          {(isSubmitting || isRegistered) && (
            <p role="status" className="register-status">
              {isRegistered ? 'Cuenta creada. Ingresando…' : 'Creando tu cuenta…'}
            </p>
          )}

          <button type="submit" disabled={isSubmitting} className="login-submit">
            {isSubmitting ? 'Creando cuenta…' : 'Crear cuenta'}
          </button>
        </form>

        <p className="access-switch">
          ¿Ya tienes una cuenta? <Link to="/login">Iniciar sesión</Link>
        </p>
      </div>
    </section>
  );
};
