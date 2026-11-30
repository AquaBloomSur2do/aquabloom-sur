import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Link, MemoryRouter, Route, Routes } from 'react-router-dom';
import { ProtectedRoute } from '../components/ProtectedRoute';
import { ApiError } from '../services/apiClient';
import { getActiveOrganizationId } from '../services/executions';
import type { LibraryResource } from '../services/library';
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

vi.mock('../services/executions', () => ({
  getActiveOrganizationId: vi.fn(),
}));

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

const orgAResource: LibraryResource = {
  id: 'resource-org-a',
  owner_organization_id: 'org-a-staging',
  title: 'Informe privado Piloto Villarrica',
  resource_type: 'document',
  lake_id: 'lake-villarrica',
  visibility: 'private',
  created_at: '2026-11-29T00:00:00Z',
  version: {
    id: 'version-org-a-1',
    resource_id: 'resource-org-a',
    version: '1.0.0',
    status: 'published',
    author: { status: 'known', name: 'Equipo Org A' },
    license: { spdx_id: 'CC-BY-4.0', url: 'https://example.org/cc-by-4' },
    source: { name: 'Repositorio científico', url: null },
    created_at: '2026-11-29T00:00:00Z',
  },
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
    vi.mocked(getActiveOrganizationId).mockResolvedValue('org-a-staging');
    mockGet.mockImplementation(async (path: string) => {
      if (path === 'library/resources') {
        return [orgAResource];
      }
      // El detalle consulta las versiones del recurso además del listado.
      if (path === 'library/resources/resource-org-a/versions') {
        return [orgAResource.version];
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
    // LibraryPage envía un AbortSignal real; se verifica el encabezado de organización.
    expect(mockGet).toHaveBeenCalledWith(
      'library/resources',
      expect.objectContaining({
        headers: { 'X-Organization-ID': 'org-a-staging' },
      })
    );

    fireEvent.click(resourceLink);
    expect(
      await screen.findByRole('heading', {
        name: 'Informe privado Piloto Villarrica',
      })
    ).toBeInTheDocument();
    expect(screen.getByText('Equipo Org A')).toBeInTheDocument();
  });

  it('permite catálogo pero rechaza el acceso a recurso protegido con la cuenta restringida', async () => {
    vi.mocked(getActiveOrganizationId).mockResolvedValue('org-b-staging');
    mockGet.mockImplementation(async (path: string) => {
      if (path === 'library/resources') {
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
