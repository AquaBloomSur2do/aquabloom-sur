import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { ApiError, apiClient } from '../services/apiClient';
import {
  createResource,
  decideLibraryReviewRequest,
  fetchActiveLibraryLakes,
  getResource,
  listLibraryResourceVersions,
  listResources,
  reviewLibraryVersion,
  type LegacyLibraryVersion,
} from '../services/library';
import type { LibraryVersion } from '../types/library';
import { LibraryPage, LibraryResourceDetail } from './Library';

vi.mock('../services/library', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../services/library')>()),
  createResource: vi.fn(),
  decideLibraryReviewRequest: vi.fn(),
  fetchActiveLibraryLakes: vi.fn(),
  getResource: vi.fn(),
  listLibraryResourceVersions: vi.fn(),
  listResources: vi.fn(),
  reviewLibraryVersion: vi.fn(),
}));

vi.mock('../services/apiClient', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../services/apiClient')>()),
  apiClient: { get: vi.fn() },
}));

let currentRole = 'investigador';
vi.mock('../contexts/useAuth', () => ({
  useAuth: () => ({ user: { id: 'user-1', app_metadata: { role: currentRole } } }),
}));

function buildVersion(overrides: Partial<LibraryVersion> = {}): LibraryVersion {
  return {
    id: 'version-1',
    resource_id: 'resource-1',
    title: 'Guía del Lago Villarrica',
    author: 'Equipo científico',
    resource_type: 'protocol',
    license: 'CC-BY-4.0',
    source_url: 'https://example.org/source',
    lake_id: 'lake-1',
    visibility: 'public',
    description: 'Protocolo de muestreo del lago.',
    number: 1,
    revision: 1,
    status: 'published',
    organization_id: 'org-1',
    owner_id: 'user-1',
    selected_version_id: 'version-1',
    published_version_id: 'version-1',
    is_official_dataset: false,
    attribution: 'Equipo científico; CC-BY-4.0; versión 1; https://example.org/source',
    created_by: 'user-1',
    created_at: '2026-11-29T00:00:00Z',
    published_by: 'user-2',
    published_at: '2026-11-29T01:00:00Z',
    file: null,
    ...overrides,
  };
}

const villarrica = buildVersion();
const llanquihue = buildVersion({
  id: 'version-2',
  resource_id: 'resource-2',
  selected_version_id: 'version-2',
  published_version_id: 'version-2',
  title: 'Monitoreo del Lago Llanquihue',
  author: null,
  lake_id: 'lake-2',
  visibility: 'organization',
  attribution: 'CC0-1.0; versión 1; https://example.org/llanquihue',
  license: 'CC0-1.0',
  source_url: 'https://example.org/llanquihue',
});

function page(items: LibraryVersion[], total = items.length, offset = 0) {
  return { items, total, limit: 20, offset };
}

function mockListByLake() {
  vi.mocked(listResources).mockImplementation(async (_limit, _offset, lakeId) => {
    if (lakeId === 'lake-1') return page([villarrica]);
    if (lakeId === 'lake-2') return page([]);
    return page([villarrica, llanquihue]);
  });
}

function renderLibraryApp(initialEntry = '/library') {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <Routes>
        <Route path="/library" element={<LibraryPage />} />
        <Route path="/library/:resourceId" element={<LibraryResourceDetail />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe('Library pages', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    currentRole = 'investigador';
    vi.mocked(fetchActiveLibraryLakes).mockResolvedValue([
      { id: 'lake-1', name: 'Lago Villarrica' },
      { id: 'lake-2', name: 'Lago Llanquihue' },
    ]);
    vi.mocked(listLibraryResourceVersions).mockResolvedValue([]);
    vi.mocked(apiClient.get).mockResolvedValue([
      { id: 'org-1', name: 'Equipo Sur', role: 'member' },
      { id: 'org-2', name: 'Solo lectura', role: 'auditor' },
    ]);
  });

  afterEach(cleanup);

  it('lista versiones visibles con atribución y enlaza al recurso por resource_id', async () => {
    vi.mocked(listResources).mockResolvedValue(page([villarrica]));

    renderLibraryApp('/library');

    expect(
      await screen.findByRole('link', { name: 'Guía del Lago Villarrica' }),
    ).toHaveAttribute('href', '/library/resource-1');
    expect(listResources).toHaveBeenCalledWith(20, 0, undefined, expect.any(AbortSignal));
    expect(screen.getByText('Equipo científico')).toBeInTheDocument();
    expect(
      screen.getByText('Equipo científico; CC-BY-4.0; versión 1; https://example.org/source'),
    ).toBeInTheDocument();
    expect(screen.getByText('Público')).toBeInTheDocument();
    expect(screen.getByText('Publicada')).toBeInTheDocument();
    expect(await screen.findByText('Lago Villarrica', { selector: 'span' })).toBeInTheDocument();
  });

  it('muestra un valor claro cuando el autor no se declaró', async () => {
    vi.mocked(listResources).mockResolvedValue(page([llanquihue]));

    renderLibraryApp('/library');

    expect(await screen.findByText('Autor no declarado')).toBeInTheDocument();
    expect(screen.getByText('Organización')).toBeInTheDocument();
  });

  it('mantiene lake_id al navegar al detalle y volver a la biblioteca', async () => {
    mockListByLake();
    vi.mocked(getResource).mockResolvedValue(villarrica);

    renderLibraryApp('/library');

    const select = await screen.findByLabelText('Filtrar por lago');
    fireEvent.change(select, { target: { value: 'lake-1' } });

    const detailLink = await screen.findByRole('link', {
      name: 'Guía del Lago Villarrica',
    });
    expect(detailLink).toHaveAttribute('href', '/library/resource-1?lake_id=lake-1');
    expect(listResources).toHaveBeenLastCalledWith(20, 0, 'lake-1', expect.any(AbortSignal));
    expect(screen.queryByText('Monitoreo del Lago Llanquihue')).not.toBeInTheDocument();

    fireEvent.click(detailLink);

    const backLink = await screen.findByRole('link', { name: 'Volver a la biblioteca' });
    expect(getResource).toHaveBeenCalledWith('resource-1');
    expect(backLink).toHaveAttribute('href', '/library?lake_id=lake-1');

    fireEvent.click(backLink);

    expect(
      await screen.findByRole('link', { name: 'Guía del Lago Villarrica' }),
    ).toBeInTheDocument();
    expect(screen.queryByText('Monitoreo del Lago Llanquihue')).not.toBeInTheDocument();
  });

  it('permite limpiar el filtro por lago desde la biblioteca', async () => {
    mockListByLake();

    renderLibraryApp('/library?lake_id=lake-1');

    expect(
      await screen.findByRole('link', { name: 'Guía del Lago Villarrica' }),
    ).toBeInTheDocument();
    expect(screen.queryByText('Monitoreo del Lago Llanquihue')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Limpiar filtro' }));

    expect(
      await screen.findByRole('link', { name: 'Monitoreo del Lago Llanquihue' }),
    ).toBeInTheDocument();
  });

  it('muestra aviso no bloqueante si falla la carga de lagos pero mantiene los recursos', async () => {
    vi.mocked(fetchActiveLibraryLakes).mockRejectedValueOnce(new Error('Error al cargar lagos'));
    vi.mocked(listResources).mockResolvedValueOnce(page([villarrica]));

    renderLibraryApp('/library');

    expect(await screen.findByRole('alert')).toHaveTextContent('Error al cargar lagos');
    expect(screen.getByRole('link', { name: 'Guía del Lago Villarrica' })).toBeInTheDocument();
  });

  it('muestra mensaje vacío contextual cuando no hay recursos para el lago seleccionado', async () => {
    mockListByLake();

    renderLibraryApp('/library?lake_id=lake-2');

    expect(
      await screen.findByText('No hay recursos visibles para el lago seleccionado.'),
    ).toBeInTheDocument();
  });

  it('pagina con offset y muestra el total que informa la API', async () => {
    const items = Array.from({ length: 20 }, (_, index) =>
      buildVersion({
        id: `version-${index}`,
        resource_id: `resource-${index}`,
        title: `Recurso ${index}`,
      }),
    );
    vi.mocked(listResources).mockImplementation(async (_limit, offset) =>
      offset === 0 ? page(items, 23, 0) : page(items.slice(0, 3), 23, 20),
    );

    renderLibraryApp('/library');

    expect(await screen.findByText('Mostrando 1–20 de 23')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Anterior' })).toBeDisabled();

    fireEvent.click(screen.getByRole('button', { name: 'Siguiente' }));

    expect(await screen.findByText('Mostrando 21–23 de 23')).toBeInTheDocument();
    expect(listResources).toHaveBeenLastCalledWith(20, 20, undefined, expect.any(AbortSignal));
    expect(screen.getByRole('button', { name: 'Siguiente' })).toBeDisabled();
  });

  it('crea un recurso con organization_id en el cuerpo y recarga el listado', async () => {
    vi.mocked(listResources).mockResolvedValue(page([]));
    vi.mocked(createResource).mockResolvedValue(
      buildVersion({ title: 'Protocolo nuevo', status: 'draft', published_version_id: null }),
    );

    renderLibraryApp('/library');

    fireEvent.click(await screen.findByRole('button', { name: '+ Registrar recurso' }));
    const form = await screen.findByRole('form', { name: 'Registrar recurso' });
    // Solo se ofrecen organizaciones con rol de autor (`admin` o `member`).
    expect(screen.getByLabelText('Organización')).toHaveDisplayValue('Equipo Sur');
    expect(screen.queryByRole('option', { name: 'Solo lectura' })).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Lago'), { target: { value: 'lake-1' } });
    fireEvent.change(screen.getByLabelText('Título'), {
      target: { value: '  Protocolo nuevo  ' },
    });
    fireEvent.change(screen.getByLabelText('Licencia'), { target: { value: 'CC-BY-4.0' } });
    fireEvent.change(screen.getByLabelText('URL de procedencia'), {
      target: { value: 'https://example.org/protocolo' },
    });
    fireEvent.change(screen.getByLabelText('Visibilidad al publicarse'), {
      target: { value: 'organization' },
    });
    fireEvent.submit(form);

    await waitFor(() =>
      expect(createResource).toHaveBeenCalledWith({
        organization_id: 'org-1',
        title: 'Protocolo nuevo',
        author: null,
        resource_type: 'protocol',
        license: 'CC-BY-4.0',
        source_url: 'https://example.org/protocolo',
        lake_id: 'lake-1',
        visibility: 'organization',
        description: '',
      }),
    );
    expect(
      await screen.findByText('Recurso "Protocolo nuevo" registrado como borrador (versión 1).'),
    ).toBeInTheDocument();
    await waitFor(() => expect(listResources).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole('form', { name: 'Registrar recurso' })).not.toBeInTheDocument();
  });

  it('muestra el error de la API al crear y conserva el formulario', async () => {
    vi.mocked(listResources).mockResolvedValue(page([]));
    vi.mocked(createResource).mockRejectedValue(
      new ApiError({ message: 'El lago no está disponible.', status: 400 }),
    );

    renderLibraryApp('/library');

    fireEvent.click(await screen.findByRole('button', { name: '+ Registrar recurso' }));
    fireEvent.change(screen.getByLabelText('Lago'), { target: { value: 'lake-1' } });
    fireEvent.change(screen.getByLabelText('Título'), { target: { value: 'Protocolo' } });
    fireEvent.change(screen.getByLabelText('Licencia'), { target: { value: 'CC-BY-4.0' } });
    fireEvent.change(screen.getByLabelText('URL de procedencia'), {
      target: { value: 'https://example.org/protocolo' },
    });
    fireEvent.submit(screen.getByRole('form', { name: 'Registrar recurso' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('El lago no está disponible.');
    expect(screen.getByLabelText('Título')).toHaveValue('Protocolo');
  });

  it('no ofrece el alta a roles globales sin permiso de autor', async () => {
    currentRole = 'auditor';
    vi.mocked(listResources).mockResolvedValue(page([villarrica]));

    renderLibraryApp('/library');

    expect(
      await screen.findByRole('link', { name: 'Guía del Lago Villarrica' }),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '+ Registrar recurso' })).not.toBeInTheDocument();
    expect(apiClient.get).not.toHaveBeenCalled();
  });

  it('muestra la ficha del recurso con su versión, lago y archivo', async () => {
    vi.mocked(getResource).mockResolvedValue(
      buildVersion({
        status: 'draft',
        number: 2,
        revision: 3,
        visibility: 'private',
        file: {
          filename: 'protocolo.md',
          content_type: 'text/plain; charset=utf-8',
          checksum: 'a'.repeat(64),
          size: 75,
        },
      }),
    );

    renderLibraryApp('/library/resource-1');

    expect(
      await screen.findByRole('heading', { name: 'Guía del Lago Villarrica' }),
    ).toBeInTheDocument();
    expect(screen.getByText('2 · revisión 3')).toBeInTheDocument();
    expect(screen.getByText('Borrador')).toBeInTheDocument();
    expect(screen.getByText('Privado')).toBeInTheDocument();
    expect(await screen.findByText('Lago Villarrica')).toBeInTheDocument();
    expect(screen.getByText(/protocolo\.md \(75 B\)/)).toBeInTheDocument();
    expect(screen.getByText('https://example.org/source')).toHaveAttribute(
      'href',
      'https://example.org/source',
    );
    expect(
      screen.getByText('Recurso de biblioteca · No pertenece al dataset oficial'),
    ).toBeInTheDocument();
  });

  it('muestra "Recurso no disponible" cuando la API responde 404', async () => {
    vi.mocked(getResource).mockRejectedValue(
      new ApiError({ message: 'El recurso no existe o no tienes acceso a él.', status: 404 }),
    );

    renderLibraryApp('/library/resource-x');

    expect(await screen.findByText('Recurso no disponible')).toBeInTheDocument();
  });

  it('muestra la ficha aunque fallen las rutas de versiones', async () => {
    vi.mocked(getResource).mockResolvedValue(villarrica);
    vi.mocked(listLibraryResourceVersions).mockRejectedValue(new Error('No disponible'));

    renderLibraryApp('/library/resource-1');

    expect(
      await screen.findByRole('heading', { name: 'Guía del Lago Villarrica' }),
    ).toBeInTheDocument();
    expect(screen.queryByLabelText('Seleccionar versión')).not.toBeInTheDocument();
  });

  it('permite registrar una decisión para una versión enviada a revisión', async () => {
    const submittedVersion: LegacyLibraryVersion = {
      id: 'version-1',
      resource_id: 'resource-1',
      version: '1.0.0',
      status: 'submitted',
      author: { status: 'known', name: 'Equipo científico' },
      license: { spdx_id: 'CC-BY-4.0', url: null },
      source: { name: 'Repositorio científico', url: null },
      created_at: '2026-11-29T00:00:00Z',
    };
    vi.mocked(getResource).mockResolvedValue(villarrica);
    vi.mocked(listLibraryResourceVersions).mockResolvedValue([submittedVersion]);
    vi.mocked(reviewLibraryVersion).mockResolvedValue({
      review_id: 'review-1',
      version_id: 'version-1',
      reviewer_id: 'reviewer-1',
      decision: 'approved',
      reason: 'Aprobado tras revisión técnica',
      previous_status: 'submitted',
      resulting_status: 'approved',
      reviewed_at: '2026-11-29T02:00:00Z',
    });

    renderLibraryApp('/library/resource-1');

    fireEvent.change(await screen.findByLabelText('Motivo de la decisión'), {
      target: { value: 'Aprobado tras revisión técnica' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Registrar decisión' }));

    await waitFor(() =>
      expect(reviewLibraryVersion).toHaveBeenCalledWith('version-1', {
        decision: 'approved',
        reason: 'Aprobado tras revisión técnica',
      }),
    );
    expect(decideLibraryReviewRequest).not.toHaveBeenCalled();
  });
});
