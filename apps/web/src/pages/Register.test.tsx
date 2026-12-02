import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AuthRequestError } from '../services/authSession';
import { Login } from './Login';
import { Register } from './Register';

const { mockRegister } = vi.hoisted(() => ({ mockRegister: vi.fn() }));

vi.mock('../contexts/useAuth', () => ({
  useAuth: () => ({
    user: null,
    token: null,
    isLoading: false,
    login: vi.fn(),
    register: mockRegister,
    logout: vi.fn(),
  }),
}));

const VALID = {
  fullName: '  Ana Ríos  ',
  email: 'ana.rios@aquabloom.local',
  password: 'lago-panguipulli-verano-2026',
};

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/register" element={<Register />} />
        <Route path="/login" element={<Login />} />
        <Route path="/dashboard" element={<h1>Panel principal</h1>} />
      </Routes>
    </MemoryRouter>
  );
}

function fillForm(overrides: Partial<Record<string, string>> = {}) {
  const data = { ...VALID, confirmPassword: VALID.password, ...overrides };
  fireEvent.change(screen.getByLabelText('Nombre completo'), { target: { value: data.fullName } });
  fireEvent.change(screen.getByLabelText('Correo electrónico'), { target: { value: data.email } });
  fireEvent.change(screen.getByLabelText('Contraseña'), { target: { value: data.password } });
  fireEvent.change(screen.getByLabelText('Confirmar contraseña'), {
    target: { value: data.confirmPassword },
  });
}

const submit = () => fireEvent.click(screen.getByRole('button', { name: 'Crear cuenta' }));

describe('Register (/register)', () => {
  beforeEach(() => {
    mockRegister.mockReset();
  });

  afterEach(cleanup);

  it('expone campos etiquetados, ayuda de contraseña y enlace a iniciar sesión', () => {
    renderAt('/register');

    expect(screen.getByRole('heading', { level: 2, name: 'Crear cuenta' })).toBeInTheDocument();
    const password = screen.getByLabelText('Contraseña');
    expect(password).toHaveAttribute('type', 'password');
    expect(password).toHaveAttribute('autocomplete', 'new-password');
    expect(password).toHaveAccessibleDescription(/Mínimo 15 caracteres/);
    expect(screen.getByLabelText('Correo electrónico')).toHaveAttribute('type', 'email');
    expect(screen.getByRole('link', { name: 'Iniciar sesión' })).toHaveAttribute('href', '/login');
  });

  it('Login enlaza a la página de registro', () => {
    renderAt('/login');
    expect(screen.getByRole('link', { name: 'Crear cuenta' })).toHaveAttribute('href', '/register');
  });

  it('valida en el cliente, marca los campos y enfoca el primero sin llamar a la API', () => {
    renderAt('/register');

    submit();

    expect(mockRegister).not.toHaveBeenCalled();
    const fullName = screen.getByLabelText('Nombre completo');
    expect(fullName).toHaveAttribute('aria-invalid', 'true');
    expect(fullName).toHaveAccessibleDescription('Ingresa tu nombre completo.');
    expect(fullName).toHaveFocus();
    expect(screen.getByLabelText('Correo electrónico')).toHaveAttribute('aria-invalid', 'true');
    expect(screen.getByLabelText('Contraseña')).toHaveAccessibleDescription(
      /al menos 15 caracteres/
    );
  });

  it('rechaza nombre en blanco, contraseña corta y confirmación distinta', () => {
    renderAt('/register');
    fillForm({ fullName: '    ', password: 'corta', confirmPassword: 'otra' });

    submit();

    expect(mockRegister).not.toHaveBeenCalled();
    expect(screen.getByText('Ingresa tu nombre completo.')).toBeInTheDocument();
    expect(screen.getByText('La contraseña debe tener al menos 15 caracteres.')).toBeInTheDocument();
    expect(screen.getByText('Las contraseñas no coinciden.')).toBeInTheDocument();
  });

  it('envía los datos al registro, muestra el progreso y entra al panel', async () => {
    let resolveRegister: () => void = () => undefined;
    mockRegister.mockImplementation(
      () => new Promise<void>((resolve) => (resolveRegister = resolve))
    );
    renderAt('/register');
    fillForm();

    submit();

    expect(await screen.findByRole('status')).toHaveTextContent('Creando tu cuenta…');
    expect(screen.getByRole('button', { name: 'Creando cuenta…' })).toBeDisabled();
    expect(mockRegister).toHaveBeenCalledWith({
      fullName: VALID.fullName,
      email: VALID.email,
      password: VALID.password,
    });

    resolveRegister();
    expect(await screen.findByRole('heading', { name: 'Panel principal' })).toBeInTheDocument();
  });

  it.each([
    [
      new AuthRequestError('El registro público está deshabilitado.', 403),
      'El registro público está deshabilitado. Solicita una cuenta al equipo administrador.',
    ],
    [
      new AuthRequestError('No se pudo registrar la cuenta.', 409),
      'No se pudo crear la cuenta con ese correo. Si ya tienes una, inicia sesión.',
    ],
    [
      new AuthRequestError('Elige una contraseña que no sea común ni repetitiva.', 422),
      'Elige una contraseña que no sea común ni repetitiva.',
    ],
    [
      new AuthRequestError('Parámetros de entrada inválidos', 422, {
        error: 'Validation Error',
        message: 'Parámetros de entrada inválidos',
        details: [{ loc: ['body', 'email'], msg: 'Value error, Correo no válido.' }],
      }),
      'Correo no válido.',
    ],
    [
      new AuthRequestError('Error interno del servicio.', 500, undefined, 'corr-reg-1'),
      'Ocurrió un error en el servicio al crear la cuenta (referencia: corr-reg-1).',
    ],
    [
      new AuthRequestError('No se pudo contactar el servicio de autenticación.', 0),
      'No se pudo contactar el servicio. Revisa tu conexión e inténtalo nuevamente.',
    ],
  ])('muestra un error claro y no navega (%#)', async (apiError, expected) => {
    mockRegister.mockRejectedValue(apiError);
    renderAt('/register');
    fillForm();

    submit();

    expect(await screen.findByRole('alert')).toHaveTextContent(expected);
    expect(screen.queryByRole('heading', { name: 'Panel principal' })).not.toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Crear cuenta' })).toBeEnabled()
    );
  });
});
