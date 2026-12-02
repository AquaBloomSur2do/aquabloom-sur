import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Link, MemoryRouter, Route, Routes } from 'react-router-dom';
import { ProtectedRoute } from '../components/ProtectedRoute';
import { ApiError } from '../services/apiClient';
import type { LibraryVersion } from '../types/library';
import Catalog from './Catalog';
import { LibraryPage, LibraryResourceDetail } from './Library';
import { Login } from './Login';

const { mockGet, mockUseAuth } = vi.hoisted(() => ({
  mockGet: vi.fn(),
  mockUseAuth: vi.fn(),
}));

vi.mock('../contexts/useAuth', () => ({
  useAuth: mockUseAuth,
}));

vi.mock('../services/apiClient', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../services/apiClient')>();
  const mockedClient = {
    ...actual.apiClient,
    get: mockGet,
  };
  return {
    ...actual,
    apiClient: mockedClient,
    default: mockedClient,
  };
});

const catalogResponse = {
  items: [
    {
      id: 'lake-villarrica',
      name: 'Lago Villarrica',
      region: 'La Araucanía',
      status: 'Active',
    },
    {
      id: 'lake-llanquihue',
      name: 'Lago Llanquihue',
      region: 'Los Lagos',
      status: 'Active',
    },
  ],
  page: 1,
  page_size: 10,
  total: 2,
};

const orgAResource: LibraryVersion = {
  id: 'version-org-a-1',
  resource_id: 'resource-org-a',
  title: 'Informe privado Piloto Villarrica',
  author: 'Equipo Org A',
  resource_type: 'report',
  license: 'CC-BY-4.0',
  source_url: 'https://example.org/informe',
  lake_id: 'lake-villarrica',
  visibility: 'private',
  description: '',
  number: 1,
  revision: 1,
  status: 'published',
  organization_id: 'org-a-staging',
  owner_id: 'user-org-a',
  selected_version_id: 'version-org-a-1',
  published_version_id: 'version-org-a-1',
  is_official_dataset: false,
  attribution: 'Equipo Org A; CC-BY-4.0; versión 1; https://example.org/informe',
  created_by: 'user-org-a',
  created_at: '2026-11-29T00:00:00Z',
  published_by: 'user-org-a',
  published_at: '2026-11-29T00:00:00Z',
  file: null,
};

function TestNavigationHub() {
  return (
    <main>
      <h1>Panel principal</h1>
      <nav aria-label="Navegación de prueba">
        <Link to="/catalog">Ir al catálogo</Link>
        <Link to="/library">Ir a la biblioteca</Link>
        <Link to="/library/resource-org-a">Abrir recurso de Org A</Link>
      </nav>
    </main>
  );
}

function renderApp(initialPath = '/login') {
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <Routes>
        <Route path="/login" element={<Login />} />
        <Route element={<ProtectedRoute />}>
          <Route path="/dashboard" element={<TestNavigationHub />} />
          <Route path="/catalog" element={<Catalog />} />
          <Route path="/library" element={<LibraryPage />} />
          <Route
            path="/library/:resourceId"
            element={<LibraryResourceDetail />}
          />
        </Route>
      </Routes>
    </MemoryRouter>
  );
}

describe('S3-93 recorrido final con cuentas de prueba', () => {
  let currentUser: { id: string; email: string } | null = null;

  beforeEach(() => {
    vi.clearAllMocks();
    currentUser = null;

    const mockLogin = vi.fn(
      async ({ email }: { email: string; password: string }) => {
        currentUser = {
          id:
            email === 'qa-org-a@aquabloom.test'
              ? 'user-org-a'
              : 'user-org-b-restricted',
          email,
        };
      }
    );

    mockUseAuth.mockImplementation(() => ({
      user: currentUser,
      login: mockLogin,
    }));
  });

  afterEach(cleanup);

  it('completa el recorrido autorizado desde inicio de sesión hasta catálogo y consulta de recurso', async () => {
    mockGet.mockImplementation(async (path: string) => {
      if (path.startsWith('library/resources?')) {
        return { items: [orgAResource], total: 1, limit: 20, offset: 0 };
      }
      if (path === 'library/resources/resource-org-a') {
        return orgAResource;
      }
      // El detalle también consulta el historial de versiones (rutas de A2).
      if (path === 'library/resources/resource-org-a/versions') {
        return [];
      }
      return catalogResponse;
    });

    renderApp('/login');

    // 1. Inicio de sesión con cuenta autorizada (Contexto A)
    fireEvent.change(screen.getByLabelText('Correo Electrónico'), {
      target: { value: 'qa-org-a@aquabloom.test' },
    });
    fireEvent.change(screen.getByLabelText('Contraseña'), {
      target: { value: 'placeholder-test-password' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Ingresar' }));

    expect(
      await screen.findByRole('heading', { name: 'Panel principal' })
    ).toBeInTheDocument();

    // 2. Consulta del catálogo público
    fireEvent.click(screen.getByRole('link', { name: 'Ir al catálogo' }));
    expect(await screen.findByText('Lago Villarrica')).toBeInTheDocument();
    expect(screen.getByText('Lago Llanquihue')).toBeInTheDocument();

    // 3. Consulta autorizada en biblioteca de Org A
    cleanup();
    renderApp('/library');

    const resourceLink = await screen.findByRole('link', {
      name: 'Informe privado Piloto Villarrica',
    });
    expect(resourceLink).toHaveAttribute('href', '/library/resource-org-a');
    // La biblioteca ya no envía X-Organization-ID: la API decide por membresías.
    const libraryCalls = mockGet.mock.calls.filter(([path]) =>
      String(path).startsWith('library/'),
    );
    expect(libraryCalls.length).toBeGreaterThan(0);
    for (const [, options] of libraryCalls) {
      expect(options?.headers?.['X-Organization-ID']).toBeUndefined();
    }

    fireEvent.click(resourceLink);
    expect(
      await screen.findByRole('heading', {
        name: 'Informe privado Piloto Villarrica',
      })
    ).toBeInTheDocument();
    expect(screen.getByText('Equipo Org A')).toBeInTheDocument();
  });

  it('permite catálogo pero rechaza el acceso a recurso protegido con la cuenta restringida', async () => {
    mockGet.mockImplementation(async (path: string) => {
      if (path.startsWith('library/resources')) {
        throw new ApiError({
          message: 'No tienes permiso para consultar recursos de otra organización.',
          status: 403,
          code: 'FORBIDDEN',
        });
      }
      return catalogResponse;
    });

    renderApp('/login');

    // 1. Inicio de sesión con cuenta restringida (Contexto B)
    fireEvent.change(screen.getByLabelText('Correo Electrónico'), {
      target: { value: 'qa-org-b@aquabloom.test' },
    });
    fireEvent.change(screen.getByLabelText('Contraseña'), {
      target: { value: 'placeholder-test-password' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Ingresar' }));

    expect(
      await screen.findByRole('heading', { name: 'Panel principal' })
    ).toBeInTheDocument();

    // 2. Acceso permitido al catálogo público
    fireEvent.click(screen.getByRole('link', { name: 'Ir al catálogo' }));
    expect(await screen.findByText('Lago Villarrica')).toBeInTheDocument();

    // 3. Intento de consulta restringida -> rechazo explícito (403)
    cleanup();
    renderApp('/library/resource-org-a');

    expect(await screen.findByRole('alert')).toBeInTheDocument();
    expect(
      screen.getByRole('heading', { name: 'Acceso denegado' })
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        'No tienes una membresía activa para consultar este recurso.'
      )
    ).toBeInTheDocument();
    expect(
      screen.queryByText('Informe privado Piloto Villarrica')
    ).not.toBeInTheDocument();
  });
});
