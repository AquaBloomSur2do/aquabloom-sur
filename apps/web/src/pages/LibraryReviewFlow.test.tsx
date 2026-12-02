import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { apiClient } from '../services/apiClient';
import type {
  LegacyLibraryVersion,
  LibraryReviewDecision,
  LibraryVersionReviewResponse,
} from '../services/library';
import type { LibraryVersion } from '../types/library';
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

const resourceVersion: LibraryVersion = {
  id: 'version-1',
  resource_id: 'resource-1',
  title: 'Protocolo de monitoreo limnológico',
  author: 'Autora principal',
  resource_type: 'protocol',
  license: 'CC-BY-4.0',
  source_url: 'https://example.org/protocolo',
  lake_id: 'lake-1',
  visibility: 'private',
  description: '',
  number: 1,
  revision: 1,
  status: 'in_review',
  organization_id: 'org-1',
  owner_id: 'user-1',
  selected_version_id: 'version-1',
  published_version_id: null,
  is_official_dataset: false,
  attribution: 'Autora principal; CC-BY-4.0; versión 1; https://example.org/protocolo',
  created_by: 'user-1',
  created_at: '2026-11-29T00:00:00Z',
  published_by: null,
  published_at: null,
  file: null,
};

// Historial con la forma anterior (rutas de versiones y revisión de A2/A4).
function createInitialVersion(): LegacyLibraryVersion {
  return {
    id: 'version-1',
    resource_id: 'resource-1',
    version: '1.0.0',
    status: 'draft',
    author: { status: 'known', name: 'Autora principal' },
    license: { spdx_id: 'CC-BY-4.0', url: 'https://example.org/license' },
    source: { name: 'Repositorio científico', url: null },
    created_at: '2026-11-29T00:00:00Z',
    review_request: null,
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
  let persistedVersion: LegacyLibraryVersion;

  beforeEach(() => {
    vi.resetAllMocks();
    persistedVersion = createInitialVersion();

    vi.mocked(apiClient.get).mockImplementation(async (path) => {
      if (path === 'library/resources/resource-1') {
        return structuredClone(resourceVersion);
      }
      if (path === 'library/resources/resource-1/versions') {
        return [structuredClone(persistedVersion)];
      }
      if (path.startsWith('lakes?')) {
        return { items: [], page: 1, page_size: 100, total: 0 };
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
        persistedVersion = {
          ...persistedVersion,
          status: response.resulting_status,
          review_request: null,
        };
        return structuredClone(response);
      }

      throw new Error(`Ruta POST inesperada: ${path}`);
    });
  });

  afterEach(cleanup);

  it('aprueba una versión enviada y conserva el estado tras volver a montar', async () => {
    persistedVersion = { ...persistedVersion, status: 'submitted' };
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
    persistedVersion = { ...persistedVersion, status: 'submitted' };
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
