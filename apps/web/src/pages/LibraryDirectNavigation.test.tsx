import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { ProtectedRoute } from '../components/ProtectedRoute';
import { ApiError, apiClient } from '../services/apiClient';
import { getActiveOrganizationId } from '../services/executions';
import type { LibraryResource } from '../services/library';
import { LibraryResourceDetail } from './Library';

const { mockUseAuth } = vi.hoisted(() => ({
  mockUseAuth: vi.fn(),
}));

vi.mock('../contexts/useAuth', () => ({
  useAuth: mockUseAuth,
}));

vi.mock('../services/apiClient', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../services/apiClient')>();
  return {
    ...actual,
    apiClient: {
      ...actual.apiClient,
      get: vi.fn(),
    },
  };
});

vi.mock('../services/executions', () => ({
  getActiveOrganizationId: vi.fn(),
}));

const publishedResource: LibraryResource = {
  id: 'resource-published',
  owner_organization_id: 'org-1',
  title: 'Guía publicada del Lago Villarrica',
  resource_type: 'document',
  lake_id: 'lake-villarrica',
  visibility: 'public',
  created_at: '2026-11-29T00:00:00Z',
  version: {
    id: 'version-2-1-0',
    resource_id: 'resource-published',
    version: '2.1.0',
    status: 'published',
    author: { status: 'known', name: 'Equipo de Limnología' },
    license: { spdx_id: 'CC-BY-4.0', url: 'https://example.org/cc-by-4' },
    source: { name: 'Repositorio científico', url: null },
    created_at: '2026-11-29T10:00:00Z',
  },
};

const otherResource: LibraryResource = {
  id: 'resource-other',
  owner_organization_id: 'org-1',
  title: 'Nota interna de calibración',
  resource_type: 'protocol',
  lake_id: 'lake-llanquihue',
  visibility: 'private',
  created_at: '2026-11-28T00:00:00Z',
  version: {
    id: 'version-1-0-0',
    resource_id: 'resource-other',
    version: '1.0.0',
    status: 'draft',
    author: { status: 'known', name: 'Laboratorio Sur' },
    license: null,
    source: { name: 'Fuente interna', url: null },
    created_at: '2026-11-28T10:00:00Z',
  },
};

function renderDirectUrl(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/login" element={<h1>Iniciar sesión</h1>} />
        <Route element={<ProtectedRoute />}>
          <Route
            path="/library/:resourceId"
            element={<LibraryResourceDetail />}
          />
        </Route>
      </Routes>
    </MemoryRouter>
  );
}

describe('S3-69 navegación directa a una ficha publicada', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    mockUseAuth.mockReturnValue({ user: { id: 'user-1' } });
    vi.mocked(getActiveOrganizationId).mockResolvedValue('org-1');
  });

  afterEach(cleanup);

  it('abre la versión publicada correcta en la URL directa y la mantiene tras recargar', async () => {
    vi.mocked(apiClient.get)
      .mockResolvedValueOnce([otherResource, publishedResource])
      .mockResolvedValueOnce([publishedResource.version])
      .mockResolvedValueOnce([otherResource, publishedResource])
      .mockResolvedValueOnce([publishedResource.version]);

    const firstLoad = renderDirectUrl('/library/resource-published');

    expect(
      await screen.findByRole('heading', {
        name: 'Guía publicada del Lago Villarrica',
      })
    ).toBeInTheDocument();
    expect(await screen.findAllByText('2.1.0')).toHaveLength(2);
    expect(screen.getAllByText('Publicada')).not.toHaveLength(0);
    expect(screen.getByText('Equipo de Limnología')).toBeInTheDocument();

    // Simula recarga completa del navegador sobre la misma URL
    firstLoad.unmount();
    renderDirectUrl('/library/resource-published');

    expect(
      await screen.findByRole('heading', {
        name: 'Guía publicada del Lago Villarrica',
      })
    ).toBeInTheDocument();
    expect(await screen.findAllByText('2.1.0')).toHaveLength(2);
    expect(screen.getAllByText('Publicada')).not.toHaveLength(0);
    expect(apiClient.get).toHaveBeenCalledTimes(4);
    expect(apiClient.get).toHaveBeenLastCalledWith(
      'library/resources/resource-published/versions',
      {
        signal: undefined,
        headers: { 'X-Organization-ID': 'org-1' },
      }
    );
  });

  it('muestra estado de recurso no disponible si el recurso no es visible para la organización', async () => {
    vi.mocked(apiClient.get).mockResolvedValue([otherResource]);

    renderDirectUrl('/library/resource-hidden-other-org');

    expect(
      await screen.findByRole('heading', { name: 'Recurso no disponible' })
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        'El recurso no existe o no está visible para tu organización.'
      )
    ).toBeInTheDocument();
    expect(
      screen.getByRole('link', { name: 'Volver a la biblioteca' })
    ).toHaveAttribute('href', '/library');
  });

  it('muestra estado de acceso denegado cuando la API responde 403', async () => {
    vi.mocked(apiClient.get).mockRejectedValue(
      new ApiError({
        message: 'Forbidden',
        status: 403,
        code: 'FORBIDDEN',
      })
    );

    renderDirectUrl('/library/resource-published');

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
      screen.getByRole('link', { name: 'Volver a la biblioteca' })
    ).toHaveAttribute('href', '/library');
  });

  it('redirige a /login si un usuario no autenticado abre directamente la URL', async () => {
    mockUseAuth.mockReturnValue({ user: null });

    renderDirectUrl('/library/resource-published');

    expect(
      await screen.findByRole('heading', { name: 'Iniciar sesión' })
    ).toBeInTheDocument();
    expect(apiClient.get).not.toHaveBeenCalled();
  });
});
