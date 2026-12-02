import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { ApiError, apiClient } from '../services/apiClient';
import {
  createResource,
  createVersion,
  decideReview,
  deleteVersionFile,
  downloadVersionFile,
  fetchActiveLibraryLakes,
  getResource,
  listResources,
  listReviews,
  listVersions,
  updateVersion,
  uploadVersionFile,
} from '../services/library';
import type { LibraryVersion } from '../types/library';
import { LibraryPage, LibraryResourceDetail } from './Library';

vi.mock('../services/library', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../services/library')>()),
  createResource: vi.fn(),
  createVersion: vi.fn(),
  decideReview: vi.fn(),
  deleteVersionFile: vi.fn(),
  downloadVersionFile: vi.fn(),
  fetchActiveLibraryLakes: vi.fn(),
  getResource: vi.fn(),
  listResources: vi.fn(),
  listReviews: vi.fn(),
  listVersions: vi.fn(),
  publishVersion: vi.fn(),
  requestReview: vi.fn(),
  updateVersion: vi.fn(),
  uploadVersionFile: vi.fn(),
  withdrawVersion: vi.fn(),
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
    vi.mocked(listVersions).mockResolvedValue({ items: [] });
    vi.mocked(listReviews).mockResolvedValue({ items: [] });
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
    vi.mocked(listVersions).mockRejectedValue(new Error('No disponible'));

    renderLibraryApp('/library/resource-1');

    expect(
      await screen.findByRole('heading', { name: 'Guía del Lago Villarrica' }),
    ).toBeInTheDocument();
    expect(screen.queryByLabelText('Seleccionar versión')).not.toBeInTheDocument();
  });

  it('un revisor registra la decisión con la revisión que está viendo', async () => {
    currentRole = 'supervisor';
    const submittedVersion = buildVersion({
      status: 'in_review',
      revision: 2,
      owner_id: 'user-2',
      published_version_id: null,
    });
    vi.mocked(getResource).mockResolvedValue({ ...submittedVersion });
    vi.mocked(listVersions).mockResolvedValue({ items: [submittedVersion] });
    vi.mocked(listReviews).mockResolvedValue({
      items: [
        {
          id: 'review-1',
          version_id: 'version-1',
          version_revision: 2,
          requested_by: 'user-2',
          requested_at: '2026-11-29T01:00:00Z',
          status: 'pending',
          decided_by: null,
          decided_at: null,
          reason: null,
        },
      ],
    });
    vi.mocked(decideReview).mockResolvedValue({
      id: 'review-1',
      version_id: 'version-1',
      version_revision: 2,
      requested_by: 'user-2',
      requested_at: '2026-11-29T01:00:00Z',
      status: 'approved',
      decided_by: 'user-1',
      decided_at: '2026-11-29T02:00:00Z',
      reason: 'Aprobado tras revisión técnica',
    });

    renderLibraryApp('/library/resource-1');

    fireEvent.change(await screen.findByLabelText('Motivo de la decisión'), {
      target: { value: 'Aprobado tras revisión técnica' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Registrar decisión' }));

    await waitFor(() =>
      expect(decideReview).toHaveBeenCalledWith('review-1', {
        expected_revision: 2,
        decision: 'approved',
        reason: 'Aprobado tras revisión técnica',
      }),
    );
  });

  it('no ofrece decidir a un miembro sin rol de revisión', async () => {
    const submittedVersion = buildVersion({
      status: 'in_review',
      owner_id: 'user-2',
      published_version_id: null,
    });
    vi.mocked(getResource).mockResolvedValue({ ...submittedVersion });
    vi.mocked(listVersions).mockResolvedValue({ items: [submittedVersion] });

    renderLibraryApp('/library/resource-1');

    expect(
      await screen.findByRole('heading', { name: 'Guía del Lago Villarrica' }),
    ).toBeInTheDocument();
    expect(screen.queryByLabelText('Motivo de la decisión')).not.toBeInTheDocument();
    expect(listReviews).not.toHaveBeenCalled();
  });

  describe('archivo de la versión (A3)', () => {
    const fileInfo = {
      filename: 'protocolo.md',
      content_type: 'text/plain; charset=utf-8',
      checksum: 'a'.repeat(64),
      size: 75,
    };
    const draft = buildVersion({
      id: 'version-2',
      number: 2,
      revision: 3,
      status: 'draft',
      selected_version_id: 'version-2',
    });

    it('el propietario sube un .md con la revisión vigente y recarga la versión', async () => {
      vi.mocked(getResource).mockResolvedValue(draft);
      vi.mocked(listVersions)
        .mockResolvedValueOnce({ items: [draft] })
        .mockResolvedValueOnce({ items: [{ ...draft, revision: 4, file: fileInfo }] });
      vi.mocked(uploadVersionFile).mockResolvedValue({ ...draft, revision: 4, file: fileInfo });

      renderLibraryApp('/library/resource-1');

      const input = await screen.findByLabelText('Subir archivo (.md o .txt)');
      fireEvent.change(input, {
        target: { files: [new File(['# Protocolo\n'], 'protocolo.md', { type: 'text/markdown' })] },
      });

      await waitFor(() =>
        expect(uploadVersionFile).toHaveBeenCalledWith(
          'resource-1',
          'version-2',
          'protocolo.md',
          3,
          '# Protocolo\n',
        ),
      );
      expect(await screen.findByText('Archivo protocolo.md cargado.')).toBeInTheDocument();
      expect(await screen.findByRole('button', { name: 'Descargar archivo' })).toBeInTheDocument();
    });

    it('rechaza en el navegador archivos que no son .md ni .txt', async () => {
      vi.mocked(getResource).mockResolvedValue(draft);
      vi.mocked(listVersions).mockResolvedValue({ items: [draft] });

      renderLibraryApp('/library/resource-1');

      fireEvent.change(await screen.findByLabelText('Subir archivo (.md o .txt)'), {
        target: { files: [new File(['%PDF'], 'informe.pdf', { type: 'application/pdf' })] },
      });

      expect(await screen.findByText('Solo se aceptan archivos .md o .txt.')).toBeInTheDocument();
      expect(uploadVersionFile).not.toHaveBeenCalled();
    });

    it('si borrar exige MFA, avisa sin recargar ni cerrar la sesión', async () => {
      const withFile = { ...draft, file: fileInfo };
      vi.mocked(getResource).mockResolvedValue(withFile);
      vi.mocked(listVersions).mockResolvedValue({ items: [withFile] });
      vi.mocked(deleteVersionFile).mockRejectedValue(
        new ApiError({
          message: 'Esta operación requiere una sesión verificada con segundo factor.',
          status: 401,
          code: 'MFA_REQUIRED',
        }),
      );

      renderLibraryApp('/library/resource-1');

      fireEvent.click(await screen.findByRole('button', { name: 'Quitar archivo' }));

      expect(
        await screen.findByText(
          'Borrar el archivo requiere una sesión con verificación en dos pasos, que la web todavía no soporta.',
        ),
      ).toBeInTheDocument();
      expect(listVersions).toHaveBeenCalledTimes(1);
      expect(screen.getByRole('button', { name: 'Quitar archivo' })).toBeInTheDocument();
    });

    it('quita el archivo con la revisión vigente y muestra la versión actualizada', async () => {
      const withFile = { ...draft, file: fileInfo };
      vi.mocked(getResource).mockResolvedValue(withFile);
      vi.mocked(listVersions)
        .mockResolvedValueOnce({ items: [withFile] })
        .mockResolvedValueOnce({ items: [{ ...draft, revision: 4, file: null }] });
      vi.mocked(deleteVersionFile).mockResolvedValue({ ...draft, revision: 4, file: null });

      renderLibraryApp('/library/resource-1');

      fireEvent.click(await screen.findByRole('button', { name: 'Quitar archivo' }));

      await waitFor(() =>
        expect(deleteVersionFile).toHaveBeenCalledWith('resource-1', 'version-2', 3),
      );
      expect(await screen.findByText('Archivo eliminado.')).toBeInTheDocument();
      expect(await screen.findByText('La versión no tiene archivo adjunto.')).toBeInTheDocument();
    });

    it('ante un 409 al subir recarga la versión y avisa que cambió', async () => {
      vi.mocked(getResource).mockResolvedValue(draft);
      vi.mocked(listVersions).mockResolvedValue({ items: [draft] });
      vi.mocked(uploadVersionFile).mockRejectedValue(
        new ApiError({ message: 'La revisión cambió.', status: 409 }),
      );

      renderLibraryApp('/library/resource-1');

      fireEvent.change(await screen.findByLabelText('Subir archivo (.md o .txt)'), {
        target: { files: [new File(['# A\n'], 'a.md', { type: 'text/markdown' })] },
      });

      expect(
        await screen.findByText(/La versión cambió mientras la editabas/),
      ).toBeInTheDocument();
      expect(listVersions).toHaveBeenCalledTimes(2);
    });

    it('quien no es propietario solo puede descargar el archivo', async () => {
      const foreign = { ...draft, owner_id: 'otra-persona', status: 'published' as const, file: fileInfo };
      vi.mocked(getResource).mockResolvedValue(foreign);
      vi.mocked(listVersions).mockResolvedValue({ items: [foreign] });
      vi.mocked(downloadVersionFile).mockResolvedValue('# Protocolo\n');
      const createObjectURL = vi.fn(() => 'blob:protocolo');
      const revokeObjectURL = vi.fn();
      vi.stubGlobal('URL', Object.assign(URL, { createObjectURL, revokeObjectURL }));

      renderLibraryApp('/library/resource-1');

      fireEvent.click(await screen.findByRole('button', { name: 'Descargar archivo' }));

      await waitFor(() =>
        expect(downloadVersionFile).toHaveBeenCalledWith('resource-1', 'version-2'),
      );
      await waitFor(() => expect(revokeObjectURL).toHaveBeenCalledWith('blob:protocolo'));
      expect(screen.queryByRole('button', { name: 'Quitar archivo' })).not.toBeInTheDocument();
      expect(screen.queryByLabelText(/Subir archivo|Reemplazar archivo/)).not.toBeInTheDocument();
      vi.unstubAllGlobals();
    });
  });

  describe('versiones (A2)', () => {
    const draft = buildVersion({
      id: 'version-2',
      number: 2,
      revision: 3,
      status: 'draft',
      selected_version_id: 'version-2',
      published_version_id: 'version-1',
    });

    it('el propietario edita un borrador enviando expected_revision', async () => {
      // El detalle del recurso entrega la versión seleccionada: el borrador.
      vi.mocked(getResource).mockResolvedValue(draft);
      vi.mocked(listVersions).mockResolvedValue({ items: [draft, villarrica] });
      vi.mocked(updateVersion).mockResolvedValue({ ...draft, title: 'Guía corregida', revision: 4 });

      renderLibraryApp('/library/resource-1');

      fireEvent.change(await screen.findByLabelText('Título'), {
        target: { value: '  Guía corregida  ' },
      });
      fireEvent.click(screen.getByRole('button', { name: 'Guardar cambios' }));

      await waitFor(() =>
        expect(updateVersion).toHaveBeenCalledWith(
          'resource-1',
          'version-2',
          {
            title: 'Guía corregida',
            author: 'Equipo científico',
            resource_type: 'protocol',
            license: 'CC-BY-4.0',
            source_url: 'https://example.org/source',
            lake_id: 'lake-1',
            visibility: 'public',
            description: 'Protocolo de muestreo del lago.',
          },
          3,
        ),
      );
      expect(await screen.findByText('Cambios guardados.')).toBeInTheDocument();
      expect(listVersions).toHaveBeenCalledTimes(2);
    });

    it('ante un 409 recarga la versión y avisa que cambió', async () => {
      vi.mocked(getResource).mockResolvedValue(villarrica);
      vi.mocked(listVersions)
        .mockResolvedValueOnce({ items: [draft] })
        .mockResolvedValueOnce({
          items: [{ ...draft, title: 'Título de otra persona', revision: 4 }],
        });
      vi.mocked(updateVersion).mockRejectedValue(
        new ApiError({ message: 'La revisión de la versión cambió.', status: 409 }),
      );

      renderLibraryApp('/library/resource-1');

      fireEvent.change(await screen.findByLabelText('Título'), {
        target: { value: 'Mi edición' },
      });
      fireEvent.click(screen.getByRole('button', { name: 'Guardar cambios' }));

      expect(
        await screen.findByText(/La versión cambió mientras la editabas/),
      ).toBeInTheDocument();
      await waitFor(() =>
        expect(screen.getByLabelText('Título')).toHaveValue('Título de otra persona'),
      );
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });

    it('crea una versión nueva desde la seleccionada y la deja seleccionada', async () => {
      const created = { ...draft, id: 'version-2', number: 2, revision: 1 };
      vi.mocked(getResource).mockResolvedValue(villarrica);
      vi.mocked(listVersions)
        .mockResolvedValueOnce({ items: [villarrica] })
        .mockResolvedValueOnce({ items: [created, villarrica] });
      vi.mocked(createVersion).mockResolvedValue(created);

      renderLibraryApp('/library/resource-1');

      fireEvent.click(await screen.findByRole('button', { name: 'Crear versión nueva' }));

      await waitFor(() =>
        expect(createVersion).toHaveBeenCalledWith('resource-1', {
          title: 'Guía del Lago Villarrica',
          author: 'Equipo científico',
          resource_type: 'protocol',
          license: 'CC-BY-4.0',
          source_url: 'https://example.org/source',
          lake_id: 'lake-1',
          visibility: 'public',
          description: 'Protocolo de muestreo del lago.',
        }),
      );
      expect(
        await screen.findByText('Se creó la versión 2 como borrador.'),
      ).toBeInTheDocument();
      expect(screen.getByLabelText('Seleccionar versión')).toHaveValue('version-2');
      // La publicada no se edita; el borrador nuevo sí.
      expect(screen.getByRole('button', { name: 'Guardar cambios' })).toBeInTheDocument();
    });

    it('no ofrece editar ni crear versiones a quien no es propietario', async () => {
      const foreign = { ...draft, owner_id: 'otra-persona' };
      vi.mocked(getResource).mockResolvedValue({ ...villarrica, owner_id: 'otra-persona' });
      vi.mocked(listVersions).mockResolvedValue({ items: [foreign] });

      renderLibraryApp('/library/resource-1');

      expect(await screen.findByLabelText('Seleccionar versión')).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Guardar cambios' })).not.toBeInTheDocument();
      expect(
        screen.queryByRole('button', { name: 'Crear versión nueva' }),
      ).not.toBeInTheDocument();
    });
  });
});
