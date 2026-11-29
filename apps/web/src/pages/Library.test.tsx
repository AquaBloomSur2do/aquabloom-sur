import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import type { LibraryResource, LibraryVersion } from '../services/library';
import { LibraryPage, LibraryResourceDetail } from './Library';

const {
  mockGetLibraryResource,
  mockListLibraryResourceVersions,
  mockListLibraryResources,
} = vi.hoisted(() => ({
  mockGetLibraryResource: vi.fn(),
  mockListLibraryResourceVersions: vi.fn(),
  mockListLibraryResources: vi.fn(),
}));

vi.mock('../services/library', () => ({
  getLibraryResource: mockGetLibraryResource,
  listLibraryResourceVersions: mockListLibraryResourceVersions,
  listLibraryResources: mockListLibraryResources,
}));

const resource: LibraryResource = {
  id: 'resource-1',
  owner_organization_id: 'org-1',
  title: 'Guía del Lago Azul',
  resource_type: 'document',
  lake_id: 'lake-1',
  visibility: 'public',
  created_at: '2026-11-29T00:00:00Z',
  version: {
    id: 'version-1',
    resource_id: 'resource-1',
    version: '1.0.0',
    status: 'published',
    author: { status: 'known', name: 'Equipo científico' },
    license: { spdx_id: 'CC-BY-4.0', url: 'https://example.org/license' },
    source: { name: 'Repositorio científico', url: 'https://example.org/source' },
    created_at: '2026-11-29T00:00:00Z',
  },
};

const versionHistory: LibraryVersion[] = [
  resource.version!,
  {
    ...resource.version!,
    id: 'version-0',
    version: '0.9.0',
    status: 'approved',
    author: { status: 'known', name: 'Equipo anterior' },
    source: { name: 'Fuente anterior', url: null },
  },
];

function renderAt(path: string, page: ReactNode) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/library" element={<LibraryPage />} />
        <Route path="/library/:resourceId" element={page} />
      </Routes>
    </MemoryRouter>
  );
}

describe('Library pages', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockListLibraryResourceVersions.mockResolvedValue(versionHistory);
  });

  afterEach(cleanup);

  it('muestra el listado con autor, licencia y enlace al detalle', async () => {
    mockListLibraryResources.mockResolvedValue([resource]);

    renderAt('/library', <LibraryResourceDetail />);

    expect(
      await screen.findByRole('link', { name: 'Guía del Lago Azul' })
    ).toHaveAttribute('href', '/library/resource-1');
    expect(screen.getByText('Equipo científico')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'CC-BY-4.0' })).toHaveAttribute(
      'href',
      'https://example.org/license'
    );
  });

  it('muestra valores claros para autor desconocido y licencia ausente', async () => {
    mockListLibraryResources.mockResolvedValue([
      {
        ...resource,
        version: {
          ...resource.version,
          author: { status: 'unknown', name: null },
          license: null,
        },
      },
    ]);

    renderAt('/library', <LibraryResourceDetail />);

    expect(await screen.findByText('Autor desconocido')).toBeInTheDocument();
    expect(screen.getByText('Sin licencia declarada')).toBeInTheDocument();
  });

  it('abre el detalle conservando autor y licencia', async () => {
    mockGetLibraryResource.mockResolvedValue(resource);

    renderAt('/library/resource-1', <LibraryResourceDetail />);

    expect(
      await screen.findByRole('heading', { name: 'Guía del Lago Azul' })
    ).toBeInTheDocument();
    expect(screen.getByText('Equipo científico')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'CC-BY-4.0' })).toHaveAttribute(
      'href',
      'https://example.org/license'
    );
    expect(
      screen.getByRole('link', { name: 'Volver a la biblioteca' })
    ).toHaveAttribute('href', '/library');
  });

  it('muestra los datos de la versión y permite seleccionar otra', async () => {
    mockGetLibraryResource.mockResolvedValue(resource);

    renderAt('/library/resource-1', <LibraryResourceDetail />);

    expect(await screen.findByText('1.0.0')).toBeInTheDocument();
    expect(screen.getByText('published')).toBeInTheDocument();
    expect(screen.getByText('Público')).toBeInTheDocument();
    expect(
      screen.getByText(
        'Recurso de biblioteca · No pertenece al dataset oficial'
      )
    ).toBeInTheDocument();
    expect(screen.getByText('Repositorio científico')).toHaveAttribute(
      'href',
      'https://example.org/source'
    );

    fireEvent.change(screen.getByLabelText('Seleccionar versión'), {
      target: { value: 'version-0' },
    });

    expect(screen.getByText('0.9.0')).toBeInTheDocument();
    expect(screen.getByText('approved')).toBeInTheDocument();
    expect(screen.getByText('Equipo anterior')).toBeInTheDocument();
    expect(screen.getByText('Fuente anterior')).toBeInTheDocument();
  });
});
