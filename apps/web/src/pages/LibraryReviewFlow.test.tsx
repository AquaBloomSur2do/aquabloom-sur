import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { ApiError, apiClient } from '../services/apiClient';
import type { LibraryReview, LibraryVersion } from '../types/library';
import { LibraryResourceDetail } from './Library';

// Flujo de revisión y publicación (A4) contra una API en memoria que aplica las mismas
// reglas de estado y revisión que `reviews_service_library.py`.

interface TestUser {
  id: string;
  app_metadata: { role: string };
  organizationRole: string;
}

const OWNER: TestUser = {
  id: 'user-1',
  app_metadata: { role: 'investigador' },
  organizationRole: 'member',
};
const ADMIN_REVIEWER: TestUser = {
  id: 'reviewer-2',
  app_metadata: { role: 'investigador' },
  organizationRole: 'admin',
};

let currentUser: TestUser = OWNER;

vi.mock('../contexts/useAuth', () => ({
  useAuth: () => ({ user: currentUser }),
}));

vi.mock('../services/apiClient', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../services/apiClient')>();
  return {
    ...actual,
    apiClient: {
      ...actual.apiClient,
      get: vi.fn(),
      post: vi.fn(),
    },
  };
});

const VERSION_PATH = 'library/resources/resource-1/versions/version-1';

function buildVersion(overrides: Partial<LibraryVersion> = {}): LibraryVersion {
  return {
    id: 'version-1',
    resource_id: 'resource-1',
    title: 'Protocolo de monitoreo limnológico',
    author: 'Autora principal',
    resource_type: 'protocol',
    license: 'CC-BY-4.0',
    source_url: 'https://example.org/protocolo',
    lake_id: 'lake-1',
    visibility: 'organization',
    description: '',
    number: 1,
    revision: 2,
    status: 'draft',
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
    file: {
      filename: 'protocolo.md',
      content_type: 'text/plain; charset=utf-8',
      checksum: 'a'.repeat(64),
      size: 75,
    },
    ...overrides,
  };
}

let version: LibraryVersion;
let reviews: LibraryReview[];

function conflict(): ApiError {
  return new ApiError({
    message: 'La revisión de la versión cambió respecto a expected_revision.',
    status: 409,
    code: 'version_conflict',
  });
}

function requireRevision(body: unknown) {
  if ((body as { expected_revision: number }).expected_revision !== version.revision) {
    throw conflict();
  }
}

function installApi() {
  vi.mocked(apiClient.get).mockImplementation(async (path: string) => {
    if (path === 'library/resources/resource-1') return structuredClone(version);
    if (path === 'library/resources/resource-1/versions') {
      return { items: [structuredClone(version)] };
    }
    if (path === `${VERSION_PATH}/reviews`) return { items: structuredClone(reviews) };
    if (path === 'organizations/') {
      return [{ id: 'org-1', name: 'Org', role: currentUser.organizationRole }];
    }
    if (path.startsWith('lakes?')) {
      return { items: [], page: 1, page_size: 100, total: 0 };
    }
    throw new Error(`Ruta GET inesperada: ${path}`);
  });

  vi.mocked(apiClient.post).mockImplementation(async (path: string, body?: unknown) => {
    if (path === `${VERSION_PATH}/reviews`) {
      requireRevision(body);
      version = { ...version, status: 'in_review' };
      const review: LibraryReview = {
        id: `review-${reviews.length + 1}`,
        version_id: 'version-1',
        version_revision: version.revision,
        requested_by: currentUser.id,
        requested_at: '2026-11-29T12:00:00Z',
        status: 'pending',
        decided_by: null,
        decided_at: null,
        reason: null,
      };
      reviews = [review, ...reviews];
      return structuredClone(review);
    }
    const decisionMatch = /^library\/reviews\/(.+)\/decision$/.exec(path);
    if (decisionMatch) {
      requireRevision(body);
      const { decision, reason } = body as { decision: 'approved' | 'rejected'; reason: string };
      version = { ...version, status: decision };
      reviews = reviews.map((review) =>
        review.id === decisionMatch[1]
          ? {
              ...review,
              status: decision,
              decided_by: currentUser.id,
              decided_at: '2026-11-29T12:30:00Z',
              reason,
            }
          : review,
      );
      return structuredClone(reviews.find((review) => review.id === decisionMatch[1]));
    }
    if (path === `${VERSION_PATH}/withdraw`) {
      requireRevision(body);
      version = { ...version, status: 'draft', revision: version.revision + 1 };
      reviews = reviews.map((review) =>
        review.status === 'pending' ? { ...review, status: 'withdrawn' } : review,
      );
      return structuredClone(version);
    }
    if (path === `${VERSION_PATH}/publish`) {
      requireRevision(body);
      version = {
        ...version,
        status: 'published',
        published_version_id: 'version-1',
        published_by: currentUser.id,
        published_at: '2026-11-29T13:00:00Z',
      };
      return structuredClone(version);
    }
    throw new Error(`Ruta POST inesperada: ${path}`);
  });
}

function renderDetail() {
  return render(
    <MemoryRouter initialEntries={['/library/resource-1']}>
      <Routes>
        <Route path="/library/:resourceId" element={<LibraryResourceDetail />} />
      </Routes>
    </MemoryRouter>,
  );
}

async function openDetail() {
  const view = renderDetail();
  expect(
    await screen.findByRole('heading', { name: 'Protocolo de monitoreo limnológico' }),
  ).toBeInTheDocument();
  return view;
}

describe('A4 revisión y publicación en la web', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    currentUser = OWNER;
    version = buildVersion();
    reviews = [];
    installApi();
  });

  afterEach(cleanup);

  it('completa el flujo: el dueño pide revisión, un revisor aprueba y un admin publica', async () => {
    const ownerVisit = await openDetail();

    fireEvent.click(await screen.findByRole('button', { name: 'Solicitar revisión' }));

    expect(await screen.findByText('Versión enviada a revisión.')).toBeInTheDocument();
    expect(apiClient.post).toHaveBeenCalledWith(
      `${VERSION_PATH}/reviews`,
      { expected_revision: 2 },
      { signal: undefined },
    );
    expect(
      await screen.findByRole('button', { name: 'Retirar solicitud de revisión' }),
    ).toBeInTheDocument();
    expect(screen.queryByRole('form', { name: 'Decidir revisión' })).not.toBeInTheDocument();
    ownerVisit.unmount();

    currentUser = ADMIN_REVIEWER;
    const reviewerVisit = await openDetail();
    const form = await screen.findByRole('form', { name: 'Decidir revisión' });
    expect(form).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Motivo de la decisión'), {
      target: { value: '  La ficha y el archivo son consistentes.  ' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Registrar decisión' }));

    expect(await screen.findByText('Versión aprobada.')).toBeInTheDocument();
    expect(apiClient.post).toHaveBeenCalledWith(
      'library/reviews/review-1/decision',
      {
        expected_revision: 2,
        decision: 'approved',
        reason: 'La ficha y el archivo son consistentes.',
      },
      { signal: undefined },
    );

    fireEvent.click(await screen.findByRole('button', { name: 'Publicar versión' }));

    expect(await screen.findByText('Versión 1 publicada.')).toBeInTheDocument();
    expect(apiClient.post).toHaveBeenCalledWith(
      `${VERSION_PATH}/publish`,
      { expected_revision: 2, expected_selected_version_id: 'version-1' },
      { signal: undefined },
    );
    expect(screen.getAllByText('Publicada').length).toBeGreaterThan(0);
    expect(screen.queryByRole('button', { name: 'Publicar versión' })).not.toBeInTheDocument();
    reviewerVisit.unmount();

    // Ninguna llamada de biblioteca envía X-Organization-ID.
    for (const call of [
      ...vi.mocked(apiClient.get).mock.calls,
      ...vi.mocked(apiClient.post).mock.calls,
    ]) {
      const options = call[call.length - 1] as { headers?: Record<string, string> } | undefined;
      expect(options?.headers?.['X-Organization-ID']).toBeUndefined();
    }
  });

  it('el revisor puede rechazar con motivo y el dueño vuelve a pedir revisión', async () => {
    version = buildVersion({ status: 'in_review' });
    reviews = [
      {
        id: 'review-1',
        version_id: 'version-1',
        version_revision: 2,
        requested_by: 'user-1',
        requested_at: '2026-11-29T12:00:00Z',
        status: 'pending',
        decided_by: null,
        decided_at: null,
        reason: null,
      },
    ];
    currentUser = ADMIN_REVIEWER;
    const reviewerVisit = await openDetail();

    fireEvent.change(await screen.findByLabelText('Decisión de revisión'), {
      target: { value: 'rejected' },
    });
    fireEvent.change(screen.getByLabelText('Motivo de la decisión'), {
      target: { value: 'Falta la fuente del protocolo.' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Registrar decisión' }));

    expect(await screen.findByText('Versión rechazada.')).toBeInTheDocument();
    expect(await screen.findByText(/Falta la fuente del protocolo\./)).toBeInTheDocument();
    reviewerVisit.unmount();

    currentUser = OWNER;
    await openDetail();
    fireEvent.click(await screen.findByRole('button', { name: 'Solicitar revisión' }));
    expect(await screen.findByText('Versión enviada a revisión.')).toBeInTheDocument();
  });

  it('el dueño retira la solicitud y la versión vuelve a borrador con revisión nueva', async () => {
    await openDetail();
    fireEvent.click(await screen.findByRole('button', { name: 'Solicitar revisión' }));
    fireEvent.click(
      await screen.findByRole('button', { name: 'Retirar solicitud de revisión' }),
    );

    expect(
      await screen.findByText('Solicitud de revisión retirada. La versión volvió a borrador.'),
    ).toBeInTheDocument();
    expect(apiClient.post).toHaveBeenLastCalledWith(
      `${VERSION_PATH}/withdraw`,
      { expected_revision: 2 },
      { signal: undefined },
    );
    expect(await screen.findByText(/revisión 3/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Solicitar revisión' })).toBeInTheDocument();
  });

  it('quien pidió la revisión no ve el formulario de decisión aunque sea admin', async () => {
    currentUser = { ...OWNER, organizationRole: 'admin' };
    await openDetail();
    fireEvent.click(await screen.findByRole('button', { name: 'Solicitar revisión' }));

    expect(
      await screen.findByRole('button', { name: 'Retirar solicitud de revisión' }),
    ).toBeInTheDocument();
    expect(screen.queryByRole('form', { name: 'Decidir revisión' })).not.toBeInTheDocument();
  });

  it('sin archivo adjunto no ofrece pedir revisión', async () => {
    version = buildVersion({ file: null });
    await openDetail();

    expect(await screen.findByRole('button', { name: 'Solicitar revisión' })).toBeDisabled();
    expect(
      screen.getByText('Adjunta el archivo de la versión antes de pedir revisión.'),
    ).toBeInTheDocument();
  });

  it('con un 409 recarga la versión y avisa', async () => {
    await openDetail();
    await screen.findByRole('button', { name: 'Solicitar revisión' });
    // Otra pestaña cambió la versión: la API ya está en la revisión 3.
    version = { ...version, revision: 3 };

    fireEvent.click(screen.getByRole('button', { name: 'Solicitar revisión' }));

    expect(
      await screen.findByText(
        'La versión cambió mientras la editabas. Cargamos su última revisión: revisa los datos y vuelve a guardar.',
      ),
    ).toBeInTheDocument();
    expect(await screen.findByText(/revisión 3/)).toBeInTheDocument();
    expect(version.status).toBe('draft');
  });

  it('explica cuando publicar exige MFA reciente', async () => {
    version = buildVersion({ status: 'approved' });
    currentUser = ADMIN_REVIEWER;
    vi.mocked(apiClient.post).mockRejectedValue(
      new ApiError({
        message: 'Esta operación requiere una sesión verificada con segundo factor.',
        status: 401,
        code: 'MFA_REQUIRED',
      }),
    );
    await openDetail();

    fireEvent.click(await screen.findByRole('button', { name: 'Publicar versión' }));

    expect(
      await screen.findByText(
        'Esta acción requiere una sesión con verificación en dos pasos reciente, que la web todavía no soporta.',
      ),
    ).toBeInTheDocument();
  });
});
