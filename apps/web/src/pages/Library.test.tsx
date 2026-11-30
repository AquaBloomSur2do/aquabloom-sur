import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import {
  decideLibraryReviewRequest,
  fetchActiveLibraryLakes,
  getLibraryResource,
  listLibraryResources,
  submitLibraryVersionForReview,
  type LibraryResource,
} from '../services/library';
import { LibraryPage, LibraryResourceDetail } from './Library';

vi.mock('../services/library', () => ({
  decideLibraryReviewRequest: vi.fn(),
  fetchActiveLibraryLakes: vi.fn(),
  getLibraryResource: vi.fn(),
  listLibraryResources: vi.fn(),
  submitLibraryVersionForReview: vi.fn(),
}));

const villarricaResource: LibraryResource = {
  id: 'resource-1',
  owner_organization_id: 'org-1',
  title: 'Guía del Lago Villarrica',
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
    created_at: '2026-11-29T00:00:00Z',
  },
};

const llanquihueResource: LibraryResource = {
  id: 'resource-2',
  owner_organization_id: 'org-1',
  title: 'Monitoreo del Lago Llanquihue',
  resource_type: 'dataset',
  lake_id: 'lake-2',
  visibility: 'private',
  created_at: '2026-11-29T00:00:00Z',
  version: {
    id: 'version-2',
    resource_id: 'resource-2',
    version: '2.0.0',
    status: 'published',
    author: { status: 'unknown', name: null },
    license: null,
    created_at: '2026-11-29T00:00:00Z',
  },
};

function renderLibraryApp(initialEntry = '/library') {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <Routes>
        <Route path="/library" element={<LibraryPage />} />
        <Route
          path="/library/:resourceId"
          element={<LibraryResourceDetail />}
        />
      </Routes>
    </MemoryRouter>
  );
}

describe('Library pages', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(fetchActiveLibraryLakes).mockResolvedValue([
      { id: 'lake-1', name: 'Lago Villarrica' },
      { id: 'lake-2', name: 'Lago Llanquihue' },
    ]);
  });

  afterEach(cleanup);

  it('muestra el listado con autor, licencia y enlace al detalle', async () => {
    vi.mocked(listLibraryResources).mockResolvedValue([villarricaResource]);

    renderLibraryApp('/library');

    expect(
      await screen.findByRole('link', { name: 'Guía del Lago Villarrica' })
    ).toHaveAttribute('href', '/library/resource-1');
    expect(screen.getByText('Equipo científico')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'CC-BY-4.0' })).toHaveAttribute(
      'href',
      'https://example.org/license'
    );
  });

  it('muestra valores claros para autor desconocido y licencia ausente', async () => {
    vi.mocked(listLibraryResources).mockResolvedValue([llanquihueResource]);

    renderLibraryApp('/library');

    expect(await screen.findByText('Autor desconocido')).toBeInTheDocument();
    expect(screen.getByText('Sin licencia declarada')).toBeInTheDocument();
  });

  it('mantiene lake_id al navegar al detalle y volver a la biblioteca', async () => {
    vi.mocked(listLibraryResources).mockImplementation(async (options) => {
      const lakeId =
        options && !(options instanceof AbortSignal) ? options.lakeId : undefined;
      if (lakeId === 'lake-1') {
        return [villarricaResource];
      }
      return [villarricaResource, llanquihueResource];
    });
    vi.mocked(getLibraryResource).mockResolvedValue(villarricaResource);

    renderLibraryApp('/library');

    const select = await screen.findByLabelText('Filtrar por lago');
    fireEvent.change(select, { target: { value: 'lake-1' } });

    const detailLink = await screen.findByRole('link', {
      name: 'Guía del Lago Villarrica',
    });
    expect(detailLink).toHaveAttribute('href', '/library/resource-1?lake_id=lake-1');
    expect(screen.queryByText('Monitoreo del Lago Llanquihue')).not.toBeInTheDocument();

    fireEvent.click(detailLink);

    const backLink = await screen.findByRole('link', {
      name: 'Volver a la biblioteca',
    });
    expect(backLink).toHaveAttribute('href', '/library?lake_id=lake-1');

    fireEvent.click(backLink);

    expect(
      await screen.findByRole('link', { name: 'Guía del Lago Villarrica' })
    ).toBeInTheDocument();
    expect(screen.queryByText('Monitoreo del Lago Llanquihue')).not.toBeInTheDocument();
  });

  it('permite limpiar el filtro por lago desde la biblioteca', async () => {
    vi.mocked(listLibraryResources).mockImplementation(async (options) => {
      const lakeId =
        options && !(options instanceof AbortSignal) ? options.lakeId : undefined;
      if (lakeId === 'lake-1') {
        return [villarricaResource];
      }
      return [villarricaResource, llanquihueResource];
    });

    renderLibraryApp('/library?lake_id=lake-1');

    expect(
      await screen.findByRole('link', { name: 'Guía del Lago Villarrica' })
    ).toBeInTheDocument();
    expect(screen.queryByText('Monitoreo del Lago Llanquihue')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Limpiar filtro' }));

    expect(
      await screen.findByRole('link', { name: 'Monitoreo del Lago Llanquihue' })
    ).toBeInTheDocument();
  });

  it('muestra aviso no bloqueante si falla la carga de lagos pero mantiene los recursos', async () => {
    vi.mocked(fetchActiveLibraryLakes).mockRejectedValueOnce(
      new Error('Error al cargar lagos')
    );
    vi.mocked(listLibraryResources).mockResolvedValueOnce([villarricaResource]);

    renderLibraryApp('/library');

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Error al cargar lagos'
    );
    expect(
      screen.getByRole('link', { name: 'Guía del Lago Villarrica' })
    ).toBeInTheDocument();
  });

  it('muestra mensaje vacío contextual cuando no hay recursos para el lago seleccionado', async () => {
    vi.mocked(listLibraryResources).mockImplementation(async (options) => {
      const lakeId =
        options && !(options instanceof AbortSignal) ? options.lakeId : undefined;
      if (lakeId === 'lake-2') {
        return [];
      }
      return [villarricaResource, llanquihueResource];
    });

    renderLibraryApp('/library?lake_id=lake-2');

    expect(
      await screen.findByText('No hay recursos visibles para el lago seleccionado.')
    ).toBeInTheDocument();
  });

  it('permite enviar una versión borrador a revisión y registrar decisión', async () => {
    const draftResource: LibraryResource = {
      ...villarricaResource,
      version: {
        id: 'version-1',
        resource_id: 'resource-1',
        version: '1.0.0',
        status: 'draft',
        author: { status: 'known', name: 'Equipo científico' },
        license: { spdx_id: 'CC-BY-4.0', url: 'https://example.org/license' },
        created_at: '2026-11-29T00:00:00Z',
        review_request: null,
      },
    };
    const submittedResource: LibraryResource = {
      ...draftResource,
      version: {
        id: 'version-1',
        resource_id: 'resource-1',
        version: '1.0.0',
        status: 'submitted',
        author: { status: 'known', name: 'Equipo científico' },
        license: { spdx_id: 'CC-BY-4.0', url: 'https://example.org/license' },
        created_at: '2026-11-29T00:00:00Z',
        review_request: {
          id: 'rev-1',
          resource_version_id: 'version-1',
          organization_id: 'org-1',
          author_id: 'user-1',
          status: 'submitted',
          decision: null,
          reason: null,
          submitted_at: '2026-11-29T01:00:00Z',
          decided_by: null,
          decided_at: null,
        },
      },
    };

    vi.mocked(getLibraryResource)
      .mockResolvedValueOnce(draftResource)
      .mockResolvedValueOnce(submittedResource);
    vi.mocked(submitLibraryVersionForReview).mockResolvedValueOnce({
      id: 'rev-1',
      resource_version_id: 'version-1',
      organization_id: 'org-1',
      author_id: 'user-1',
      status: 'submitted',
      decision: null,
      reason: null,
      submitted_at: '2026-11-29T01:00:00Z',
      decided_by: null,
      decided_at: null,
    });
    vi.mocked(decideLibraryReviewRequest).mockResolvedValueOnce({
      id: 'rev-1',
      resource_version_id: 'version-1',
      organization_id: 'org-1',
      author_id: 'user-1',
      status: 'approved',
      decision: 'approved',
      reason: 'Aprobado tras revisión técnica',
      submitted_at: '2026-11-29T01:00:00Z',
      decided_by: 'reviewer-1',
      decided_at: '2026-11-29T02:00:00Z',
    });

    renderLibraryApp('/library/resource-1');

    fireEvent.click(await screen.findByRole('button', { name: 'Enviar versión a revisión' }));
    expect(submitLibraryVersionForReview).toHaveBeenCalledWith('version-1');

    fireEvent.change(await screen.findByLabelText('Motivo de la decisión'), {
      target: { value: 'Aprobado tras revisión técnica' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Registrar decisión' }));

    expect(decideLibraryReviewRequest).toHaveBeenCalledWith('rev-1', {
      decision: 'approved',
      reason: 'Aprobado tras revisión técnica',
    });
  });
});
