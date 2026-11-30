import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { apiClient } from '../services/apiClient';
import { getActiveOrganizationId } from '../services/executions';
import type {
  LibraryResource,
  LibraryReviewDecision,
  LibraryVersionReviewResponse,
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
      source: { name: 'Repositorio científico', url: null },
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

describe('S3-72 decisiones web de revisión', () => {
  let persistedResource: LibraryResource;

  beforeEach(() => {
    vi.resetAllMocks();
    persistedResource = createInitialResource();
    vi.mocked(getActiveOrganizationId).mockResolvedValue('org-1');

    vi.mocked(apiClient.get).mockImplementation(async (path) => {
      if (path === 'library/resources') {
        return [structuredClone(persistedResource)];
      }
      if (path === 'library/resources/resource-1/versions') {
        return persistedResource.version
          ? [structuredClone(persistedResource.version)]
          : [];
      }
      throw new Error(`Ruta GET inesperada: ${path}`);
    });

    vi.mocked(apiClient.post).mockImplementation(async (path, body) => {
      if (path === 'library/versions/version-1/reviews') {
        const payload = body as {
          decision: LibraryReviewDecision;
          reason: string;
        };
        const response: LibraryVersionReviewResponse = {
          review_id: 'review-1',
          version_id: 'version-1',
          reviewer_id: 'reviewer-2',
          decision: payload.decision,
          reason: payload.reason,
          previous_status: 'submitted',
          resulting_status:
            payload.decision === 'approved' ? 'approved' : 'draft',
          reviewed_at: '2026-11-29T12:30:00Z',
        };
        if (persistedResource.version) {
          persistedResource = {
            ...persistedResource,
            version: {
              ...persistedResource.version,
              status: response.resulting_status,
              review_request: null,
            },
          };
        }
        return structuredClone(response);
      }

      throw new Error(`Ruta POST inesperada: ${path}`);
    });
  });

  afterEach(cleanup);

  it('aprueba una versión enviada y conserva el estado tras volver a montar', async () => {
    if (persistedResource.version) {
      persistedResource = {
        ...persistedResource,
        version: { ...persistedResource.version, status: 'submitted' },
      };
    }
    const firstVisit = renderDetail();

    expect(
      await screen.findByRole('heading', {
        name: 'Protocolo de monitoreo limnológico',
      })
    ).toBeInTheDocument();
    expect(screen.getAllByText('En revisión').length).toBeGreaterThan(0);

    fireEvent.change(await screen.findByLabelText('Decisión de revisión'), {
      target: { value: 'approved' },
    });
    fireEvent.change(screen.getByLabelText('Motivo de la decisión'), {
      target: { value: 'Criterios técnicos verificados.' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Registrar decisión' }));
    await waitFor(() => expect(apiClient.post).toHaveBeenCalledTimes(1));

    expect(await screen.findAllByText('Aprobada')).not.toHaveLength(0);

    firstVisit.unmount();
    renderDetail();

    expect(await screen.findAllByText('Aprobada')).not.toHaveLength(0);
    expect(
      screen.queryByRole('button', { name: 'Registrar decisión' })
    ).not.toBeInTheDocument();
  });

  it('devuelve a borrador la versión cuando se solicitan cambios', async () => {
    if (persistedResource.version) {
      persistedResource = {
        ...persistedResource,
        version: { ...persistedResource.version, status: 'submitted' },
      };
    }
    renderDetail();

    fireEvent.change(await screen.findByLabelText('Decisión de revisión'), {
      target: { value: 'changes_requested' },
    });
    fireEvent.change(screen.getByLabelText('Motivo de la decisión'), {
      target: { value: 'Falta adjuntar anexo metodológico.' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Registrar decisión' }));
    await waitFor(() => expect(apiClient.post).toHaveBeenCalledTimes(1));
    expect(await screen.findAllByText('Borrador')).not.toHaveLength(0);
    expect(
      screen.queryByRole('button', { name: 'Registrar decisión' })
    ).not.toBeInTheDocument();
  });
});
