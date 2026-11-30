import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { apiClient } from '../services/apiClient';
import { getActiveOrganizationId } from '../services/executions';
import type {
  LibraryResource,
  LibraryReviewDecision,
  LibraryReviewRequest,
} from '../services/library';
import { LibraryResourceDetail } from './Library';

vi.mock('../services/apiClient', async (importOriginal) => {
  const actual = await importOriginal<
    typeof import('../services/apiClient')
  >();
  return {
    ...actual,
    apiClient: {
      ...actual.apiClient,
      get: vi.fn(),
      post: vi.fn(),
    },
  };
});

vi.mock('../services/executions', () => ({
  getActiveOrganizationId: vi.fn(),
}));

function createInitialResource(): LibraryResource {
  return {
    id: 'resource-1',
    owner_organization_id: 'org-1',
    title: 'Protocolo de monitoreo limnológico',
    resource_type: 'document',
    lake_id: 'lake-1',
    visibility: 'private',
    created_at: '2026-11-29T00:00:00Z',
    version: {
      id: 'version-1',
      resource_id: 'resource-1',
      version: '1.0.0',
      status: 'draft',
      author: { status: 'known', name: 'Autora principal' },
      license: { spdx_id: 'CC-BY-4.0', url: 'https://example.org/license' },
      created_at: '2026-11-29T00:00:00Z',
      review_request: null,
    },
  };
}

function renderDetail() {
  return render(
    <MemoryRouter initialEntries={['/library/resource-1']}>
      <Routes>
        <Route
          path="/library/:resourceId"
          element={<LibraryResourceDetail />}
        />
      </Routes>
    </MemoryRouter>
  );
}

describe('S3-72 recorrido web de revisión', () => {
  let persistedResource: LibraryResource;

  beforeEach(() => {
    vi.clearAllMocks();
    persistedResource = createInitialResource();
    vi.mocked(getActiveOrganizationId).mockResolvedValue('org-1');

    vi.mocked(apiClient.get).mockImplementation(async (path) => {
      if (path === 'library/resources') {
        return [structuredClone(persistedResource)];
      }
      throw new Error(`Ruta GET inesperada: ${path}`);
    });

    vi.mocked(apiClient.post).mockImplementation(async (path, body) => {
      if (path === 'library/versions/version-1/review-requests') {
        const request: LibraryReviewRequest = {
          id: 'review-1',
          resource_version_id: 'version-1',
          organization_id: 'org-1',
          author_id: 'author-1',
          status: 'submitted',
          decision: null,
          reason: null,
          submitted_at: '2026-11-29T12:00:00Z',
          decided_by: null,
          decided_at: null,
        };
        if (persistedResource.version) {
          persistedResource = {
            ...persistedResource,
            version: {
              ...persistedResource.version,
              status: 'submitted',
              review_request: request,
            },
          };
        }
        return structuredClone(request);
      }

      if (path === 'library/review-requests/review-1/decision') {
        const payload = body as {
          decision: LibraryReviewDecision;
          reason: string;
        };
        const decidedRequest: LibraryReviewRequest = {
          id: 'review-1',
          resource_version_id: 'version-1',
          organization_id: 'org-1',
          author_id: 'author-1',
          status: payload.decision,
          decision: payload.decision,
          reason: payload.reason,
          submitted_at: '2026-11-29T12:00:00Z',
          decided_by: 'reviewer-2',
          decided_at: '2026-11-29T12:30:00Z',
        };
        if (persistedResource.version) {
          persistedResource = {
            ...persistedResource,
            version: {
              ...persistedResource.version,
              status: payload.decision,
              review_request: decidedRequest,
            },
          };
        }
        return structuredClone(decidedRequest);
      }

      throw new Error(`Ruta POST inesperada: ${path}`);
    });
  });

  afterEach(cleanup);

  it('envía a revisión, aprueba y conserva el estado al desmontar y volver a montar', async () => {
    const firstVisit = renderDetail();

    expect(
      await screen.findByRole('heading', {
        name: 'Protocolo de monitoreo limnológico',
      })
    ).toBeInTheDocument();
    expect(screen.getAllByText('Borrador').length).toBeGreaterThan(0);

    fireEvent.click(
      screen.getByRole('button', { name: 'Enviar versión a revisión' })
    );

    expect(
      await screen.findByLabelText('Decisión de revisión')
    ).toBeInTheDocument();
    expect(screen.getAllByText('En revisión').length).toBeGreaterThan(0);

    fireEvent.change(screen.getByLabelText('Decisión de revisión'), {
      target: { value: 'approved' },
    });
    fireEvent.change(screen.getByLabelText('Motivo de la decisión'), {
      target: { value: 'Criterios técnicos verificados.' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Registrar decisión' }));
    await waitFor(() => expect(apiClient.post).toHaveBeenCalledTimes(2));

    expect(
      await screen.findByText('Criterios técnicos verificados.')
    ).toBeInTheDocument();
    expect(screen.getAllByText('Aprobada').length).toBeGreaterThan(0);

    firstVisit.unmount();
    renderDetail();

    expect(
      await screen.findByText('Criterios técnicos verificados.')
    ).toBeInTheDocument();
    expect(screen.getAllByText('Aprobada').length).toBeGreaterThan(0);
    expect(
      screen.queryByRole('button', { name: 'Enviar versión a revisión' })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Registrar decisión' })
    ).not.toBeInTheDocument();
  });

  it('conserva los cambios solicitados y el motivo al recargar la página', async () => {
    const firstVisit = renderDetail();

    fireEvent.click(
      await screen.findByRole('button', { name: 'Enviar versión a revisión' })
    );

    fireEvent.change(
      await screen.findByLabelText('Decisión de revisión'),
      { target: { value: 'changes_requested' } }
    );
    fireEvent.change(screen.getByLabelText('Motivo de la decisión'), {
      target: { value: 'Falta adjuntar anexo metodológico.' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Registrar decisión' }));
    await waitFor(() => expect(apiClient.post).toHaveBeenCalledTimes(2));

    expect(
      await screen.findByText('Falta adjuntar anexo metodológico.')
    ).toBeInTheDocument();
    expect(screen.getAllByText('Cambios solicitados').length).toBeGreaterThan(0);

    firstVisit.unmount();
    renderDetail();

    expect(
      await screen.findByText('Falta adjuntar anexo metodológico.')
    ).toBeInTheDocument();
    expect(screen.getAllByText('Cambios solicitados').length).toBeGreaterThan(0);
  });
});
