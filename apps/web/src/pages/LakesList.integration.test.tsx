import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// Integración S3-40 / AQU-384: monta <App /> en /lakes (pantalla real: LakesList)
// y recorre Vista -> apiClient real -> fetch -> Response HTTP, sin mockear apiClient.

const API_URL = 'http://gateway.test/api/v1';
const ACCESS_TOKEN = 'token-s3-40';
const CORRELATION_ID = 'corr-s3-40-lakes';

vi.mock('../services/authSession', () => ({
  getAccessToken: () => 'token-s3-40',
  refreshSession: vi.fn().mockResolvedValue(null),
  setSession: vi.fn(),
  AUTH_BASE_URL: 'http://localhost:8000',
}));

vi.mock('../contexts/useAuth', () => ({
  useAuth: () => ({
    user: {
      id: '11111111-1111-4111-8111-111111111111',
      app_metadata: { role: 'administrador' },
    },
    token: 'token-s3-40',
    isLoading: false,
    login: vi.fn(),
    logout: vi.fn(),
  }),
}));

vi.mock('../components/Map/BaseMap', () => ({
  default: () => <div data-testid="base-map" />,
}));

// Fixtures alineados con PaginatedLakes / LakeSummary de GET /api/v1/lakes.
const VILLARRICA = {
  id: '5f0c7c1e-9a6b-4f3d-8f0a-1d2e3c4b5a61',
  name: 'Lago Villarrica',
  region: 'La Araucanía',
  description: 'Lago con monitoreo de floraciones algales.',
  status: 'active',
  stations_count: 3,
};

const RANCO = {
  id: '7a1d2e3f-4b5c-4d6e-9f70-8a9b0c1d2e3f',
  name: 'Lago Ranco',
  region: 'Los Ríos',
  description: 'Lago con estaciones de muestreo DGA.',
  status: 'active',
  stations_count: 2,
};

type LakeFixture = typeof VILLARRICA;

const paginated = (items: LakeFixture[]) => ({
  items,
  page: 1,
  page_size: 10,
  total: items.length,
});

const jsonResponse = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: {
      'Content-Type': 'application/json',
      'X-Correlation-ID': CORRELATION_ID,
    },
  });

// Sobre emitido por http_exception_handler del Gateway (apps/api/app/main.py).
const gatewayForbidden = () =>
  jsonResponse(
    {
      error: 'HTTP Error',
      message: 'No tienes permisos para consultar el catálogo de lagos.',
    },
    403,
  );

// Sobre documentado en COMMON_ERRORS[403] (apps/api/app/core/responses.py).
const documentedForbidden = () =>
  jsonResponse(
    {
      code: 'FORBIDDEN',
      message: 'No tienes permiso catalog:read',
      details: {},
      request_id: 'req-124def',
    },
    403,
  );

interface RecordedRequest {
  url: URL;
  method: string;
  authorization: string | null;
}

let lakesReplies: Array<() => Response> = [];
let lakesRequests: RecordedRequest[] = [];
let unexpectedRequests: string[] = [];

const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
  const url = new URL(String(input));
  const headers = new Headers(init?.headers);

  // Vista previa de cobertura del Dashboard (lakes?page=1&limit=5): no es LakesList.
  if (url.pathname === '/api/v1/lakes' && url.searchParams.get('limit') === '5') {
    return jsonResponse(paginated([]));
  }

  if (url.pathname === '/api/v1/lakes') {
    lakesRequests.push({
      url,
      method: init?.method ?? 'GET',
      authorization: headers.get('Authorization'),
    });
    const reply = lakesReplies.shift();
    if (!reply) {
      unexpectedRequests.push(`sin respuesta preparada: ${url.href}`);
      return jsonResponse({ error: 'HTTP Error', message: 'Sin fixture' }, 500);
    }
    return reply();
  }

  if (url.pathname === '/api/v1/dashboard/profiles') {
    return jsonResponse([]);
  }

  if (url.pathname === '/api/v1/dashboard/summary') {
    return jsonResponse({
      active_lakes_count: 0,
      active_stations_count: 0,
      visible_organizations_count: 0,
    });
  }

  if (url.pathname.startsWith('/api/v1/lakes/')) {
    // Detalle de lago tras "Ver detalle": fuera del alcance de esta prueba.
    return jsonResponse({ error: 'Not Found', message: 'Fuera de alcance' }, 404);
  }

  unexpectedRequests.push(url.href);
  return jsonResponse({ error: 'HTTP Error', message: 'Ruta inesperada' }, 500);
});

async function renderAppAt(path: string, replies: Array<() => Response>) {
  lakesReplies = [...replies];
  window.history.pushState({}, '', path);
  const { default: App } = await import('../App');
  render(<App />);
}

function mainNav() {
  return within(screen.getByRole('navigation', { name: 'Navegación principal' }));
}

async function revisitLakesFromSidebar() {
  fireEvent.click(mainNav().getByRole('link', { name: 'Dashboard' }));
  await waitFor(() => expect(window.location.pathname).toBe('/dashboard'));
  expect(screen.queryByRole('heading', { name: 'Listado de Lagos' })).not.toBeInTheDocument();
  fireEvent.click(mainNav().getByRole('link', { name: 'Catálogo de Lagos' }));
  await waitFor(() => expect(window.location.pathname).toBe('/lakes'));
}

const rowFor = (lake: LakeFixture) =>
  screen.queryByRole('button', { name: `Ver detalle del lago ${lake.name}` });

function expectNoLakeRows(lakes: LakeFixture[]) {
  for (const lake of lakes) {
    expect(rowFor(lake)).not.toBeInTheDocument();
    expect(screen.queryByText(lake.name)).not.toBeInTheDocument();
  }
}

function expectNoListResidue(lakes: LakeFixture[]) {
  expectNoLakeRows(lakes);
  expect(screen.queryByText('Cantidad de estaciones')).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Ver detalle' })).not.toBeInTheDocument();
}

function expectNoErrorResidue() {
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(screen.queryByText('Acceso denegado')).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Reintentar' })).not.toBeInTheDocument();
  expect(screen.queryByText('Error inesperado al consultar la API')).not.toBeInTheDocument();
}

function expectNoLoading() {
  expect(screen.queryByText('Cargando lagos activos...')).not.toBeInTheDocument();
}

async function expectValidState(visible: LakeFixture[], absent: LakeFixture[]) {
  for (const lake of visible) {
    const row = await screen.findByRole('button', {
      name: `Ver detalle del lago ${lake.name}`,
    });
    expect(within(row).getByText(lake.name)).toBeInTheDocument();
    expect(within(row).getByText(lake.region)).toBeInTheDocument();
    expect(within(row).getByText(lake.status)).toBeInTheDocument();
    expect(within(row).getByText(String(lake.stations_count))).toBeInTheDocument();
    expect(within(row).getByRole('button', { name: 'Ver detalle' })).toBeInTheDocument();
  }
  expect(screen.getAllByRole('button', { name: 'Ver detalle' })).toHaveLength(visible.length);
  expect(screen.getByText('Cantidad de estaciones')).toBeInTheDocument();
  expectNoLakeRows(absent);
  expectNoErrorResidue();
  expectNoLoading();
  expect(
    screen.queryByText('No hay lagos activos registrados en este momento.'),
  ).not.toBeInTheDocument();
  expect(screen.queryByTestId('base-map')).not.toBeInTheDocument();
}

async function expectForbiddenState(absent: LakeFixture[]) {
  const alert = await screen.findByRole('alert');
  expect(alert).toHaveTextContent('Acceso denegado');
  expect(alert).toHaveTextContent('No tienes permisos para consultar los lagos.');
  expect(screen.getAllByRole('alert')).toHaveLength(1);
  expect(screen.queryByRole('button', { name: 'Reintentar' })).not.toBeInTheDocument();
  expect(screen.queryByText('Error inesperado al consultar la API')).not.toBeInTheDocument();
  expect(
    screen.queryByText('No hay lagos activos registrados en este momento.'),
  ).not.toBeInTheDocument();
  expectNoListResidue(absent);
  expectNoLoading();
  expect(screen.queryByTestId('base-map')).not.toBeInTheDocument();
}

async function expectEmptyState(absent: LakeFixture[]) {
  expect(
    await screen.findByText('No hay lagos activos registrados en este momento.'),
  ).toBeInTheDocument();
  expectNoListResidue(absent);
  expectNoErrorResidue();
  expectNoLoading();
  expect(screen.queryByTestId('base-map')).not.toBeInTheDocument();
}

function expectLakesRequests(count: number) {
  expect(lakesRequests).toHaveLength(count);
  for (const request of lakesRequests) {
    expect(request.url.origin + request.url.pathname).toBe(`${API_URL}/lakes`);
    // LakesList pide el catálogo completo por páginas de 100 (el máximo del Gateway);
    // con estas fixtures basta la primera.
    expect(request.url.searchParams.get('page')).toBe('1');
    expect(request.url.searchParams.get('limit')).toBe('100');
    expect(request.method).toBe('GET');
    expect(request.authorization).toBe(`Bearer ${ACCESS_TOKEN}`);
  }
  expect(unexpectedRequests).toEqual([]);
}

describe('Integración de la consulta web de lagos en /lakes (S3-40 / AQU-384)', () => {
  beforeEach(() => {
    vi.resetModules();
    vi.stubEnv('VITE_API_URL', `${API_URL}/`);
    vi.stubGlobal('fetch', fetchMock);
    fetchMock.mockClear();
    lakesReplies = [];
    lakesRequests = [];
    unexpectedRequests = [];
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
    window.history.pushState({}, '', '/');
  });

  it('monta LakesList como la vista real de /lakes', async () => {
    await renderAppAt('/lakes', [() => jsonResponse(paginated([VILLARRICA]))]);

    expect(
      await screen.findByRole('heading', { name: 'Listado de Lagos' }),
    ).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Catálogo de Lagos' })).not.toBeInTheDocument();
    await expectValidState([VILLARRICA], []);
    expectLakesRequests(1);
  });

  it('distingue válido -> 403 -> vacío -> válido sin residuos y navega al lago vigente', async () => {
    await renderAppAt('/lakes', [
      () => jsonResponse(paginated([VILLARRICA])),
      gatewayForbidden,
      () => jsonResponse(paginated([])),
      () => jsonResponse(paginated([RANCO])),
    ]);

    await expectValidState([VILLARRICA], [RANCO]);

    await revisitLakesFromSidebar();
    await expectForbiddenState([VILLARRICA, RANCO]);

    await revisitLakesFromSidebar();
    await expectEmptyState([VILLARRICA, RANCO]);

    await revisitLakesFromSidebar();
    await expectValidState([RANCO], [VILLARRICA]);

    expectLakesRequests(4);

    fireEvent.click(screen.getByRole('button', { name: 'Ver detalle' }));
    await waitFor(() => expect(window.location.pathname).toBe(`/lakes/${RANCO.id}`));
    expect(window.location.pathname).not.toBe(`/lakes/${VILLARRICA.id}`);
  });

  it('distingue válido -> vacío sin dejar filas, conteos ni alertas previas', async () => {
    await renderAppAt('/lakes', [
      () => jsonResponse(paginated([VILLARRICA, RANCO])),
      () => jsonResponse(paginated([])),
    ]);

    await expectValidState([VILLARRICA, RANCO], []);

    await revisitLakesFromSidebar();
    await expectEmptyState([VILLARRICA, RANCO]);
    expect(screen.queryByText(String(VILLARRICA.stations_count))).not.toBeInTheDocument();

    expectLakesRequests(2);
  });

  it.each([
    ['sobre del Gateway {error, message}', gatewayForbidden],
    ['sobre documentado {code, message, details, request_id}', documentedForbidden],
  ])('distingue 403 (%s) -> válido sin alerta residual', async (_label, forbidden) => {
    await renderAppAt('/lakes', [forbidden, () => jsonResponse(paginated([VILLARRICA]))]);

    await expectForbiddenState([VILLARRICA]);

    await revisitLakesFromSidebar();
    await expectValidState([VILLARRICA], []);

    expectLakesRequests(2);
  });
});
