import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import type { LibraryResource } from '../services/library';
import { LibraryPage, LibraryResourceDetail } from './Library';

const {
  mockDecideLibraryReviewRequest,
  mockGetLibraryResource,
  mockListLibraryResources,
  mockSubmitLibraryVersionForReview,
} = vi.hoisted(() => ({
  mockDecideLibraryReviewRequest: vi.fn(),
  mockGetLibraryResource: vi.fn(),
  mockListLibraryResources: vi.fn(),
  mockSubmitLibraryVersionForReview: vi.fn(),
}));

vi.mock('../services/library', () => ({
  decideLibraryReviewRequest: mockDecideLibraryReviewRequest,
  getLibraryResource: mockGetLibraryResource,
  listLibraryResources: mockListLibraryResources,
  submitLibraryVersionForReview: mockSubmitLibraryVersionForReview,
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
    created_at: '2026-11-29T00:00:00Z',
  },
};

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

  it('envía un borrador a revisión y muestra el estado recargado desde la API', async () => {
    const submittedResource: LibraryResource = {
      ...resource,
      version: {
        ...resource.version!,
        status: 'submitted',
        review_request: {
          id: 'review-1',
          resource_version_id: 'version-1',
          organization_id: 'org-1',
          author_id: 'author-1',
          status: 'submitted',
          decision: null,
          reason: null,
          submitted_at: '2026-11-29T00:00:00Z',
          decided_by: null,
          decided_at: null,
        },
      },
    };
    mockGetLibraryResource
      .mockResolvedValueOnce({
        ...resource,
        version: { ...resource.version!, status: 'draft' },
      })
      .mockResolvedValueOnce(submittedResource);
    mockSubmitLibraryVersionForReview.mockResolvedValue(
      submittedResource.version?.review_request
    );

    renderAt('/library/resource-1', <LibraryResourceDetail />);

    fireEvent.click(
      await screen.findByRole('button', { name: 'Enviar versión a revisión' })
    );

    await waitFor(() => {
      expect(mockSubmitLibraryVersionForReview).toHaveBeenCalledWith(
        'version-1'
      );
      expect(mockGetLibraryResource).toHaveBeenCalledTimes(2);
      expect(screen.getAllByText('En revisión').length).toBeGreaterThan(0);
    });
    expect(
      screen.getByRole('button', { name: 'Registrar decisión' })
    ).toBeInTheDocument();
  });

  it('registra una decisión y muestra el motivo tras recargar desde la API', async () => {
    const submittedResource: LibraryResource = {
      ...resource,
      version: {
        ...resource.version!,
        status: 'submitted',
        review_request: {
          id: 'review-1',
          resource_version_id: 'version-1',
          organization_id: 'org-1',
          author_id: 'author-1',
          status: 'submitted',
          decision: null,
          reason: null,
          submitted_at: '2026-11-29T00:00:00Z',
          decided_by: null,
          decided_at: null,
        },
      },
    };
    const decidedResource: LibraryResource = {
      ...submittedResource,
      version: {
        ...submittedResource.version!,
        status: 'changes_requested',
        review_request: {
          ...submittedResource.version!.review_request!,
          status: 'changes_requested',
          decision: 'changes_requested',
          reason: 'Incluir metodología.',
          decided_by: 'reviewer-1',
          decided_at: '2026-11-29T01:00:00Z',
        },
      },
    };
    mockGetLibraryResource
      .mockResolvedValueOnce(submittedResource)
      .mockResolvedValueOnce(decidedResource);
    mockDecideLibraryReviewRequest.mockResolvedValue(
      decidedResource.version?.review_request
    );

    renderAt('/library/resource-1', <LibraryResourceDetail />);

    fireEvent.change(
      await screen.findByLabelText('Decisión de revisión'),
      { target: { value: 'changes_requested' } }
    );
    fireEvent.change(screen.getByLabelText('Motivo de la decisión'), {
      target: { value: 'Incluir metodología.' },
    });
    fireEvent.click(
      screen.getByRole('button', { name: 'Registrar decisión' })
    );

    await waitFor(() => {
      expect(mockDecideLibraryReviewRequest).toHaveBeenCalledWith('review-1', {
        decision: 'changes_requested',
        reason: 'Incluir metodología.',
      });
      expect(mockGetLibraryResource).toHaveBeenCalledTimes(2);
      expect(screen.getAllByText('Cambios solicitados').length).toBeGreaterThan(
        0
      );
      expect(screen.getByText('Incluir metodología.')).toBeInTheDocument();
    });
  });
});
