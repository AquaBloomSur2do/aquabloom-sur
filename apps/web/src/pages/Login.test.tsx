import '@testing-library/jest-dom/vitest';
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Login } from './Login'; 
import { MemoryRouter } from 'react-router-dom';
import { AuthRequestError } from '../services/authSession';

vi.mock('react-router-dom', async (importOriginal) => ({
  ...(await importOriginal<typeof import('react-router-dom')>()),
  useNavigate: () => vi.fn(),
}));

const mockLogin = vi.fn();
vi.mock('../contexts/useAuth', () => ({
  useAuth: () => ({
    login: mockLogin,
  }),
}));

describe('Página Login (Suite S2-085 integrada con S2-080)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('muestra validación de campos vacíos nativa de HTML5 y no invoca el login', async () => {
    render(
      <MemoryRouter>
        <Login />
      </MemoryRouter>
    );
    const user = userEvent.setup();

    const submitButton = screen.getByRole('button', { name: /ingresar/i });
    await user.click(submitButton);

    expect(mockLogin).not.toHaveBeenCalled();
  });

  const submitWithError = async (error: unknown) => {
    mockLogin.mockRejectedValueOnce(error);
    vi.spyOn(console, 'error').mockImplementation(() => {});

    render(
      <MemoryRouter>
        <Login />
      </MemoryRouter>
    );
    const user = userEvent.setup();

    await user.type(screen.getByLabelText(/correo electrónico/i), 'test@aquabloom.cl');
    await user.type(screen.getByLabelText(/contraseña/i), 'clave123');
    await user.click(screen.getByRole('button', { name: /ingresar/i }));
  };

  it('muestra el mensaje estándar de credenciales inválidas al fallar la autenticación', async () => {
    await submitWithError(new AuthRequestError('Credenciales inválidas', 401));

    expect(await screen.findByText(/credenciales inválidas\. verifica tu correo y contraseña\./i)).toBeInTheDocument();
  });

  it('distingue un servicio inalcanzable de credenciales inválidas', async () => {
    await submitWithError(new AuthRequestError('No se pudo contactar el servicio de autenticación.', 0));

    expect(await screen.findByText(/no se pudo contactar el servicio de autenticación/i)).toBeInTheDocument();
    expect(screen.queryByText(/credenciales inválidas/i)).not.toBeInTheDocument();
  });

  it('explica que la cuenta requiere MFA cuando la API responde MFA_REQUIRED', async () => {
    await submitWithError(
      new AuthRequestError('Se requiere el segundo factor.', 401, {
        error: 'Unauthorized',
        message: 'Se requiere el segundo factor.',
        details: { code: 'MFA_REQUIRED' },
      })
    );

    expect(await screen.findByText(/verificación en dos pasos \(MFA\) activa/i)).toBeInTheDocument();
    expect(screen.queryByText(/credenciales inválidas/i)).not.toBeInTheDocument();
  });

  it('avisa cuando hay demasiados intentos (429)', async () => {
    await submitWithError(new AuthRequestError('Too many requests', 429));

    expect(await screen.findByText(/demasiados intentos/i)).toBeInTheDocument();
  });

  it('muestra error del servicio con la referencia de correlación ante un 5xx', async () => {
    await submitWithError(new AuthRequestError('Internal error', 503, undefined, 'abc-123'));

    expect(
      await screen.findByText(/ocurrió un error en el servicio al iniciar sesión \(referencia: abc-123\)/i)
    ).toBeInTheDocument();
  });

  it('llama al hook de autenticación cuando el formato de credenciales es válido', async () => {
    mockLogin.mockResolvedValueOnce({});

    render(
      <MemoryRouter>
        <Login />
      </MemoryRouter>
    );
    const user = userEvent.setup();

    await user.type(screen.getByLabelText(/correo electrónico/i), 'usuario@aquabloom.cl');
    await user.type(screen.getByLabelText(/contraseña/i), 'PasswordSegura123!');
    await user.click(screen.getByRole('button', { name: /ingresar/i }));

    expect(mockLogin).toHaveBeenCalledTimes(1);
    expect(mockLogin).toHaveBeenCalledWith({
      email: 'usuario@aquabloom.cl',
      password: 'PasswordSegura123!',
    });
  });
});
