import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { ProtectedRoute } from '../components/ProtectedRoute';
import { ApiError, apiClient } from '../services/apiClient';
import type { LibraryVersion } from '../types/library';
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

const publishedVersion: LibraryVersion = {
  id: 'version-2',
  resource_id: 'resource-published',
  title: 'Guía publicada del Lago Villarrica',
  author: 'Equipo de Limnología',
  resource_type: 'protocol',
  license: 'CC-BY-4.0',
  source_url: 'https://example.org/guia',
  lake_id: 'lake-villarrica',
  visibility: 'public',
  description: '',
  number: 2,
  revision: 1,
  status: 'published',
  organization_id: 'org-1',
  owner_id: 'user-9',
  selected_version_id: 'version-2',
  published_version_id: 'version-2',
  is_official_dataset: false,
  attribution: 'Equipo de Limnología; CC-BY-4.0; versión 2; https://example.org/guia',
  created_by: 'user-9',
  created_at: '2026-11-29T10:00:00Z',
  published_by: 'user-2',
  published_at: '2026-11-29T11:00:00Z',
  file: null,
};

const LAKES_PAGE = {
  items: [{ id: 'lake-villarrica', name: 'Lago Villarrica', status: 'active' }],
  page: 1,
  page_size: 100,
  total: 1,
};

function mockApi(resource: LibraryVersion | Error) {
  vi.mocked(apiClient.get).mockImplementation(async (path: string) => {
    if (path.startsWith('lakes?')) return LAKES_PAGE;
    if (path.endsWith('/versions')) return [];
    if (path === `library/resources/${publishedVersion.resource_id}`) {
      if (resource instanceof Error) throw resource;
      return resource;
    }
    throw new ApiError({ message: 'No encontrado', status: 404 });
  });
}

function renderDirectUrl(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/login" element={<h1>Iniciar sesión</h1>} />
        <Route element={<ProtectedRoute />}>
          <Route path="/library/:resourceId" element={<LibraryResourceDetail />} />
        </Route>
      </Routes>
    </MemoryRouter>,
  );
}

describe('S3-69 navegación directa a una ficha publicada', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    mockUseAuth.mockReturnValue({ user: { id: 'user-1' } });
  });

  afterEach(cleanup);

  it('abre la versión publicada en la URL directa y la mantiene tras recargar', async () => {
    mockApi(publishedVersion);

    const firstLoad = renderDirectUrl('/library/resource-published');

    expect(
      await screen.findByRole('heading', { name: 'Guía publicada del Lago Villarrica' }),
    ).toBeInTheDocument();
    expect(screen.getByText('2 · revisión 1')).toBeInTheDocument();
    expect(screen.getByText('Publicada')).toBeInTheDocument();
    expect(screen.getByText('Equipo de Limnología')).toBeInTheDocument();
    expect(await screen.findByText('Lago Villarrica')).toBeInTheDocument();

    // Simula recarga completa del navegador sobre la misma URL.
    firstLoad.unmount();
    renderDirectUrl('/library/resource-published');

    expect(
      await screen.findByRole('heading', { name: 'Guía publicada del Lago Villarrica' }),
    ).toBeInTheDocument();
    expect(apiClient.get).toHaveBeenCalledWith('library/resources/resource-published', {
      signal: undefined,
    });
    for (const call of vi.mocked(apiClient.get).mock.calls) {
      const options = call[1] as { headers?: Record<string, string> } | undefined;
      expect(options?.headers?.['X-Organization-ID']).toBeUndefined();
    }
  });

  it('muestra estado de recurso no disponible si la API responde 404', async () => {
    mockApi(publishedVersion);

    renderDirectUrl('/library/resource-hidden-other-org');

    expect(
      await screen.findByRole('heading', { name: 'Recurso no disponible' }),
    ).toBeInTheDocument();
    expect(
      screen.getByText('El recurso no existe o no está visible para tu organización.'),
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Volver a la biblioteca' })).toHaveAttribute(
      'href',
      '/library',
    );
  });

  it('muestra estado de acceso denegado cuando la API responde 403', async () => {
    mockApi(new ApiError({ message: 'Forbidden', status: 403, code: 'FORBIDDEN' }));

    renderDirectUrl('/library/resource-published');

    expect(await screen.findByRole('alert')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Acceso denegado' })).toBeInTheDocument();
    expect(
      screen.getByText('No tienes una membresía activa para consultar este recurso.'),
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Volver a la biblioteca' })).toHaveAttribute(
      'href',
      '/library',
    );
  });

  it('redirige a /login si un usuario no autenticado abre directamente la URL', async () => {
    mockUseAuth.mockReturnValue({ user: null });

    renderDirectUrl('/library/resource-published');

    expect(await screen.findByRole('heading', { name: 'Iniciar sesión' })).toBeInTheDocument();
    expect(apiClient.get).not.toHaveBeenCalled();
  });
});
