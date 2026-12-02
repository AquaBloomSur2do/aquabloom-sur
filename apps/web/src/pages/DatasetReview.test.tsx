import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '../services/apiClient';
import { DatasetReview } from './DatasetReview';

const { mockGet, mockPost, mockPatch, authState } = vi.hoisted(() => ({
  mockGet: vi.fn(),
  mockPost: vi.fn(),
  mockPatch: vi.fn(),
  authState: { role: 'administrador' },
}));

vi.mock('../services/apiClient', async (importOriginal) => {
  const original = await importOriginal<typeof import('../services/apiClient')>();
  return { ...original, apiClient: { get: mockGet, post: mockPost, patch: mockPatch } };
});

vi.mock('../services/authSession', () => ({
  AUTH_BASE_URL: 'https://api.test',
  getAccessToken: () => 'token-dataset',
  refreshSession: vi.fn(async () => null),
}));

vi.mock('../contexts/useAuth', () => ({
  useAuth: () => ({ user: { app_metadata: { role: authState.role } } }),
}));

const REVIEW_PATH =
  'datasets/review?page_size=100&version_page_size=100&membership_page_size=100&decision_page_size=100&org_membership_page_size=100';

type Decision = { id: string; decision: 'accepted' | 'rejected'; reason: string; decided_at: string };

const membership = (id: string, sceneId: string, decisions: Decision[] = []) => ({
  id,
  version_id: 'version-1',
  scene_provider: 'SYNTHETIC-EVALUATION',
  scene_external_id: sceneId,
  added_at: '2026-11-30T10:00:00Z',
  decisions: decisions.map((decision) => ({
    ...decision,
    membership_id: id,
    decided_by: 'user-1',
  })),
});

function reviewWith(state: string, memberships: ReturnType<typeof membership>[]) {
  return {
    items: [
      {
        id: 'dataset-1',
        organization_id: 'org-1',
        name: 'EVAL - Dataset de práctica 1',
        description: 'Datos sintéticos para evaluación.',
        created_at: '2026-11-27T18:16:05Z',
        versions: [
          {
            id: 'version-1',
            dataset_id: 'dataset-1',
            version_number: 1,
            state,
            status: state,
            created_at: '2026-11-27T18:16:05Z',
            memberships,
          },
        ],
      },
    ],
    page: 1,
    page_size: 100,
    has_more: false,
    has_more_versions: false,
    has_more_memberships: false,
    has_more_decisions: false,
    has_more_org_memberships: false,
  };
}

let review = reviewWith('DRAFT', []);
let orgRole = 'administrador';

function mockApi(extra: (path: string) => unknown = () => undefined) {
  mockGet.mockImplementation((path: string) => {
    const custom = extra(path);
    if (custom !== undefined) return custom instanceof Error ? Promise.reject(custom) : Promise.resolve(custom);
    if (path === REVIEW_PATH) return Promise.resolve(review);
    if (path === 'organizations/') {
      return Promise.resolve([{ id: 'org-1', name: 'EVAL - Equipo 1', role: orgRole }]);
    }
    if (path === 'lakes?page=1&limit=100') {
      return Promise.resolve({
        items: [{ id: 'lake-1', name: 'EVAL - Lago Villarrica', region: 'Araucanía' }],
        total: 1,
      });
    }
    if (path.startsWith('lakes/lake-1/scenes?')) {
      return Promise.resolve({
        items: [
          { id: 'scene-1', lake_id: 'lake-1', scene_identifier: 'EVAL-SYNTHETIC-L01-1', acquisition_date: '2026-11-01', created_at: '' },
          { id: 'scene-2', lake_id: 'lake-1', scene_identifier: 'EVAL-SYNTHETIC-L01-2', acquisition_date: '2026-11-02', created_at: '' },
        ],
        page: 1,
        page_size: 100,
        total: 2,
      });
    }
    if (path === 'lakes/lake-1/stations?status_filter=active') {
      return Promise.resolve([{ id: 'station-1', code: 'EST-01', name: 'Bahía Norte' }]);
    }
    return Promise.reject(new Error(`ruta inesperada ${path}`));
  });
}

const renderPage = () => render(<DatasetReview />);

async function searchScenes(prefix: 'add-scenes' | 'training-data') {
  const lake = await screen.findByRole('option', { name: /EVAL - Lago Villarrica/ });
  fireEvent.change(lake.closest('select')!, { target: { value: 'lake-1' } });
  fireEvent.click(screen.getByRole('button', { name: 'Buscar escenas' }));
  await waitFor(() =>
    expect(mockGet).toHaveBeenCalledWith(expect.stringMatching(/^lakes\/lake-1\/scenes\?start_date=2020-01-01&end_date=/)),
  );
  expect(document.getElementById(`${prefix}-lake`)).toBeInTheDocument();
}

describe('DatasetReview (API en PostgreSQL)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    review = reviewWith('DRAFT', []);
    orgRole = 'administrador';
    authState.role = 'administrador';
  });

  afterEach(cleanup);

  it('lee la respuesta paginada {items} y muestra el dataset con su organización', async () => {
    review = reviewWith('IN_REVIEW', [
      membership('m-1', 'EVAL-SYNTHETIC-L01-1', [
        { id: 'd-1', decision: 'rejected', reason: 'Nubes', decided_at: '2026-11-30T11:00:00Z' },
        { id: 'd-2', decision: 'accepted', reason: 'Revisada de nuevo', decided_at: '2026-11-30T12:00:00Z' },
      ]),
      membership('m-2', 'EVAL-SYNTHETIC-L01-2'),
    ]);
    mockApi();
    renderPage();

    expect(await screen.findByRole('heading', { name: 'EVAL - Dataset de práctica 1' })).toBeInTheDocument();
    expect(mockGet).toHaveBeenCalledWith(REVIEW_PATH);
    expect(screen.getByText(/EVAL - Equipo 1 · creado/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /EVAL - Dataset de práctica 1/ })).toHaveAttribute(
      'aria-pressed',
      'true',
    );

    const table = screen.getByRole('table', { name: 'Escenas de la versión' });
    const rows = within(table).getAllByRole('row').slice(1);
    // Cuenta la ÚLTIMA decisión, no la primera.
    expect(rows[0]).toHaveTextContent('Aceptada');
    expect(rows[0]).toHaveTextContent('Revisada de nuevo');
    expect(rows[0]).toHaveTextContent('2 decisiones');
    expect(rows[1]).toHaveTextContent('Sin decisión');
    expect(screen.getByRole('listitem', { current: 'step' })).toHaveTextContent('En revisión');
  });

  it('registra una decisión con motivo y recarga la versión', async () => {
    review = reviewWith('IN_REVIEW', [membership('m-1', 'EVAL-SYNTHETIC-L01-1')]);
    mockApi();
    mockPost.mockResolvedValue({ id: 'd-1' });
    renderPage();

    const reason = await screen.findByLabelText('Motivo para EVAL-SYNTHETIC-L01-1');
    fireEvent.change(screen.getByLabelText('Decisión para EVAL-SYNTHETIC-L01-1'), {
      target: { value: 'rejected' },
    });
    fireEvent.change(reason, { target: { value: '  Nubosidad alta  ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Guardar' }));

    await waitFor(() =>
      expect(mockPost).toHaveBeenCalledWith('datasets/memberships/m-1/decisions', {
        decision: 'rejected',
        reason: 'Nubosidad alta',
      }),
    );
    expect(await screen.findByText('Escena EVAL-SYNTHETIC-L01-1 rechazada.')).toBeInTheDocument();
    expect(mockGet.mock.calls.filter(([path]) => path === REVIEW_PATH)).toHaveLength(2);
  });

  it('no deja aprobar con escenas sin decisión y explica por qué', async () => {
    review = reviewWith('IN_REVIEW', [
      membership('m-1', 'EVAL-SYNTHETIC-L01-1', [
        { id: 'd-1', decision: 'accepted', reason: 'OK', decided_at: '2026-11-30T12:00:00Z' },
      ]),
      membership('m-2', 'EVAL-SYNTHETIC-L01-2'),
    ]);
    mockApi();
    renderPage();

    expect(await screen.findByRole('button', { name: 'Aprobar versión' })).toBeDisabled();
    expect(screen.getByRole('note')).toHaveTextContent('Para aprobar: Falta decidir 1 escena.');
  });

  it('aprueba con PATCH .../state cuando la revisión está completa', async () => {
    review = reviewWith('IN_REVIEW', [
      membership('m-1', 'EVAL-SYNTHETIC-L01-1', [
        { id: 'd-1', decision: 'accepted', reason: 'OK', decided_at: '2026-11-30T12:00:00Z' },
      ]),
    ]);
    mockApi();
    mockPatch.mockImplementation(async () => {
      review = reviewWith('APPROVED', review.items[0].versions[0].memberships);
      return { state: 'APPROVED' };
    });
    renderPage();

    fireEvent.click(await screen.findByRole('button', { name: 'Aprobar versión' }));

    await waitFor(() =>
      expect(mockPatch).toHaveBeenCalledWith('datasets/versions/version-1/state', { state: 'APPROVED' }),
    );
    expect(await screen.findByText('Versión aprobada. Ya se puede publicar.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Publicar versión' })).toBeEnabled();
    // Aprobada: el contenido queda fijo y no se ofrecen formularios de decisión.
    expect(screen.queryByRole('button', { name: 'Guardar' })).not.toBeInTheDocument();
    expect(screen.queryByRole('tab', { name: 'Agregar escenas' })).not.toBeInTheDocument();
  });

  it('muestra el mensaje de la API cuando rechaza el cambio de estado', async () => {
    mockApi();
    mockPatch.mockRejectedValue(
      new ApiError({ message: 'Transición de estado no permitida.', status: 400 }),
    );
    renderPage();

    fireEvent.click(await screen.findByRole('button', { name: 'Enviar a revisión' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Transición de estado no permitida.');
  });

  it('agrega escenas del lago a la versión y omite las que ya están', async () => {
    review = reviewWith('DRAFT', [membership('m-1', 'EVAL-SYNTHETIC-L01-1')]);
    mockApi();
    mockPost.mockResolvedValue({ message: 'ok', count: 1, inserted: [] });
    renderPage();

    fireEvent.click(await screen.findByRole('tab', { name: 'Agregar escenas' }));
    await searchScenes('add-scenes');

    const existing = await screen.findByRole('checkbox', { name: /EVAL-SYNTHETIC-L01-1/ });
    expect(existing).toBeDisabled();
    expect(existing).toBeChecked();
    fireEvent.click(screen.getByRole('checkbox', { name: /EVAL-SYNTHETIC-L01-2/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Agregar 1 escena' }));

    await waitFor(() =>
      expect(mockPost).toHaveBeenCalledWith('datasets/versions/version-1/candidates', {
        candidate_ids: ['scene-2'],
      }),
    );
    expect(await screen.findByText('1 escena agregada a la versión.')).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /Escenas/ })).toHaveAttribute('aria-selected', 'true');
  });

  it('no deja marcar más de 50 escenas por envío y envía exactamente las marcadas', async () => {
    const many = Array.from({ length: 51 }, (_, index) => ({
      id: `scene-${index + 1}`,
      lake_id: 'lake-1',
      scene_identifier: `EVAL-MANY-${String(index + 1).padStart(2, '0')}`,
      acquisition_date: '2026-11-01',
      created_at: '',
    }));
    mockApi((path) =>
      path.startsWith('lakes/lake-1/scenes?')
        ? { items: many, page: 1, page_size: 100, total: 51 }
        : undefined,
    );
    mockPost.mockResolvedValue({ message: 'ok', count: 50, inserted: [] });
    renderPage();

    fireEvent.click(await screen.findByRole('tab', { name: 'Agregar escenas' }));
    await searchScenes('add-scenes');
    const boxes = await screen.findAllByRole('checkbox');
    boxes.forEach((box) => fireEvent.click(box));

    expect(screen.getByRole('button', { name: 'Agregar 50 escenas' })).toBeEnabled();
    expect(boxes[50]).toBeDisabled();
    expect(boxes[50]).not.toBeChecked();
    expect(screen.getByText(/Llegaste al máximo de 50 escenas por envío/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Agregar 50 escenas' }));
    await waitFor(() => expect(mockPost).toHaveBeenCalled());
    const [, body] = mockPost.mock.calls[0] as [string, { candidate_ids: string[] }];
    expect(body.candidate_ids).toHaveLength(50);
    expect(body.candidate_ids).not.toContain('scene-51');
  });

  it('registra muestra de clorofila-a y observación NDCI enlazadas a la escena', async () => {
    mockApi();
    mockPost.mockImplementation(async (path: string) =>
      path === 'samples' ? { id: 'sample-1' } : { id: 'obs-1' },
    );
    renderPage();

    fireEvent.click(await screen.findByRole('tab', { name: 'Datos de entrenamiento' }));
    await searchScenes('training-data');

    fireEvent.change(await screen.findByLabelText('Escena'), { target: { value: 'scene-2' } });
    await screen.findByRole('option', { name: 'EST-01 · Bahía Norte' });
    fireEvent.change(screen.getByLabelText('Estación de muestreo'), { target: { value: 'station-1' } });
    fireEvent.change(screen.getByLabelText('Clorofila-a (µg/L)'), { target: { value: '12.5' } });
    fireEvent.change(screen.getByLabelText('NDCI (−1 a 1)'), { target: { value: '0.21' } });
    fireEvent.click(screen.getByRole('button', { name: 'Guardar muestra y NDCI' }));

    await waitFor(() => expect(mockPost).toHaveBeenCalledTimes(2));
    expect(mockPost).toHaveBeenNthCalledWith(1, 'samples', {
      station_id: 'station-1',
      chlorophyll_a_ug_l: 12.5,
      collected_at: '2026-11-02T12:00:00Z',
      metadata: { source: 'dataset-ui', scene_identifier: 'EVAL-SYNTHETIC-L01-2' },
    });
    expect(mockPost).toHaveBeenNthCalledWith(2, 'observations', {
      scene_id: 'scene-2',
      sample_id: 'sample-1',
      index_value: 0.21,
      quality: 'ACEPTABLE',
      bands: { NDCI: 0.21 },
      spectral_index: 'NDCI',
      unit: 'adimensional',
    });
    expect(await screen.findByText(/Datos guardados para EVAL-SYNTHETIC-L01-2/)).toBeInTheDocument();
  });

  it('en una versión publicada muestra el CSV de entrenamiento y lo descarga con la sesión', async () => {
    review = reviewWith('PUBLISHED', [
      membership('m-1', 'EVAL-SYNTHETIC-L01-1', [
        { id: 'd-1', decision: 'accepted', reason: 'OK', decided_at: '2026-11-30T12:00:00Z' },
      ]),
    ]);
    mockApi((path) =>
      path === 'datasets/versions/version-1/training-file'
        ? {
            version_id: 'version-1',
            manifest_id: 'manifest-1',
            variables: ['acquisition_date', 'ndci', 'chlorophyll_a'],
            sources: ['SYNTHETIC-EVALUATION:EVAL-SYNTHETIC-L01-1'],
            checksum: 'abc123',
            download_url: '/api/v1/datasets/versions/version-1/training-file/download',
            is_synthetic: false,
          }
        : undefined,
    );
    const fetchMock = vi.fn(async () => new Response('acquisition_date,ndci,chlorophyll_a\r\n'));
    vi.stubGlobal('fetch', fetchMock);
    // jsdom no implementa createObjectURL: se define solo durante esta prueba.
    const urlApi = URL as unknown as Record<string, unknown>;
    urlApi.createObjectURL = vi.fn(() => 'blob:csv');
    urlApi.revokeObjectURL = vi.fn();
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    renderPage();

    fireEvent.click(await screen.findByRole('tab', { name: 'CSV de entrenamiento' }));
    expect(await screen.findByText('abc123')).toBeInTheDocument();
    expect(screen.getByText('1 escena')).toBeInTheDocument();
    expect(screen.queryByRole('tab', { name: 'Agregar escenas' })).not.toBeInTheDocument();
    // El CSV ya está generado: datos nuevos no entrarían en esta versión.
    expect(screen.queryByRole('tab', { name: 'Datos de entrenamiento' })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Descargar CSV de entrenamiento' }));
    await waitFor(() => expect(click).toHaveBeenCalled());
    expect(fetchMock).toHaveBeenCalledWith(
      'https://api.test/api/v1/datasets/versions/version-1/training-file/download',
      { headers: { Authorization: 'Bearer token-dataset' } },
    );
    vi.unstubAllGlobals();
    click.mockRestore();
    delete urlApi.createObjectURL;
    delete urlApi.revokeObjectURL;
  });

  it('un auditor solo consulta: sin acciones de estado ni formularios', async () => {
    orgRole = 'auditor';
    authState.role = 'auditor';
    review = reviewWith('IN_REVIEW', [membership('m-1', 'EVAL-SYNTHETIC-L01-1')]);
    mockApi();
    renderPage();

    expect(
      await screen.findByText('Solo un administrador o supervisor de la organización puede cambiar el estado.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('group', { name: 'Acciones de la versión' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Guardar' })).not.toBeInTheDocument();
    expect(screen.queryByRole('tab', { name: 'Agregar escenas' })).not.toBeInTheDocument();
    expect(screen.queryByRole('tab', { name: 'Datos de entrenamiento' })).not.toBeInTheDocument();
  });

  it('si la carga falla muestra el error y permite reintentar', async () => {
    mockApi((path) => (path === REVIEW_PATH ? new Error('Error de red o servidor no disponible') : undefined));
    renderPage();

    expect(await screen.findByRole('alert')).toHaveTextContent('Error de red o servidor no disponible');
    mockApi();
    fireEvent.click(screen.getByRole('button', { name: 'Reintentar' }));
    expect(await screen.findByRole('heading', { name: 'EVAL - Dataset de práctica 1' })).toBeInTheDocument();
  });
});
