import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { FallbackLayout } from '../layouts/FallbackLayout';
import { NotFound } from './NotFound';

const { authState, mockGet } = vi.hoisted(() => ({
  authState: { user: null as null | Record<string, unknown> },
  mockGet: vi.fn(),
}));

vi.mock('../contexts/useAuth', () => ({
  useAuth: () => ({
    user: authState.user,
    isLoading: false,
    logout: vi.fn(),
  }),
}));

vi.mock('../services/apiClient', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../services/apiClient')>()),
  apiClient: { get: mockGet, post: vi.fn() },
}));

const LOGGED_USER = {
  id: 'user-1',
  email: 'investigadora@aquabloom.cl',
  app_metadata: { role: 'administrador' },
  memberships: [],
};

function renderAt(entries: string[]) {
  return render(
    <MemoryRouter initialEntries={entries} initialIndex={entries.length - 1}>
      <Routes>
        <Route path="/organizations" element={<p>Vista de Administración</p>} />
        <Route path="/dashboard" element={<p>Vista del dashboard</p>} />
        <Route element={<FallbackLayout />}>
          <Route path="*" element={<NotFound />} />
        </Route>
      </Routes>
    </MemoryRouter>,
  );
}

describe('404 con y sin sesión', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    authState.user = null;
  });

  afterEach(cleanup);

  it('con sesión muestra el 404 dentro del layout privado y vuelve a la página anterior', () => {
    authState.user = LOGGED_USER;
    renderAt(['/organizations', '/members-inexistente']);

    expect(screen.getByRole('heading', { name: 'Página no encontrada' })).toBeInTheDocument();
    expect(screen.getByRole('navigation', { name: 'Navegación principal' })).toBeInTheDocument();
    expect(screen.getByText(/Tu sesión sigue abierta/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Ir al dashboard' })).toHaveAttribute(
      'href',
      '/dashboard',
    );
    expect(screen.queryByRole('link', { name: 'Iniciar Sesión' })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Volver a la página anterior' }));
    expect(screen.getByText('Vista de Administración')).toBeInTheDocument();
  });

  it('con sesión y sin página anterior solo ofrece ir al dashboard', () => {
    authState.user = LOGGED_USER;
    renderAt(['/no-existe']);

    expect(
      screen.queryByRole('button', { name: 'Volver a la página anterior' }),
    ).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('link', { name: 'Ir al dashboard' }));
    expect(screen.getByText('Vista del dashboard')).toBeInTheDocument();
  });

  it('sin sesión muestra el 404 público con "Volver al inicio"', () => {
    renderAt(['/no-existe']);

    expect(screen.getByRole('heading', { name: 'Página no encontrada' })).toBeInTheDocument();
    expect(
      screen.queryByRole('navigation', { name: 'Navegación principal' }),
    ).not.toBeInTheDocument();
    const card = screen.getByRole('heading', { name: 'Página no encontrada' }).closest('section');
    expect(within(card!).getByRole('link', { name: 'Volver al inicio' })).toHaveAttribute(
      'href',
      '/',
    );
  });
});

describe('App: rutas de Administración', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    authState.user = LOGGED_USER;
    mockGet.mockImplementation((path: string) => {
      if (path === 'organizations/') {
        return Promise.resolve([{ id: 'org-1', name: 'Centro Limnológico', role: 'admin' }]);
      }
      return Promise.resolve([]);
    });
  });

  afterEach(cleanup);

  it('el enlace antiguo /members vuelve a Administración sin cerrar la sesión', async () => {
    window.history.pushState({}, '', '/members');
    const { default: App } = await import('../App');
    render(<App />);

    expect(await screen.findByText('Centro Limnológico')).toBeInTheDocument();
    expect(window.location.pathname).toBe('/organizations');
    expect(
      screen.getByRole('link', { name: 'Administrar miembros' }),
    ).toHaveAttribute('href', '/organizations/org-1/members');
    expect(screen.getByRole('navigation', { name: 'Navegación principal' })).toBeInTheDocument();
  });

  it('una ruta inexistente con sesión mantiene la barra lateral', async () => {
    window.history.pushState({}, '', '/ruta-que-no-existe');
    const { default: App } = await import('../App');
    render(<App />);

    expect(screen.getByRole('heading', { name: 'Página no encontrada' })).toBeInTheDocument();
    expect(screen.getByRole('navigation', { name: 'Navegación principal' })).toBeInTheDocument();
  });
});
