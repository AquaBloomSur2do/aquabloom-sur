import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import {
  afterEach,
  beforeEach,
  describe,
  expect,
  it,
  vi,
} from 'vitest';
import {
  MemoryRouter,
  Route,
  Routes,
  useLocation,
  useNavigate,
} from 'react-router-dom';
import { LibraryPage } from './LibraryPage';
import { LibraryResourceDetail } from './LibraryResourceDetail';

const { mockGet } = vi.hoisted(() => ({ mockGet: vi.fn() }));

vi.mock('../services/apiClient', async (importOriginal) => {
  const original = await importOriginal<typeof import('../services/apiClient')>();
  return { ...original, apiClient: { ...original.apiClient, get: mockGet } };
});

function LibraryTestRoutes() {
  const location = useLocation();
  const navigate = useNavigate();

  return (
    <>
      <output data-testid="current-location">
        {location.pathname}
        {location.search}
      </output>
      <button type="button" onClick={() => navigate(-1)}>
        Simular atrás del navegador
      </button>
      <Routes>
        <Route path="/library" element={<LibraryPage />} />
        <Route
          path="/library/:resourceId"
          element={<LibraryResourceDetail />}
        />
      </Routes>
    </>
  );
}

function renderLibrary(initialEntry = '/library') {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <LibraryTestRoutes />
    </MemoryRouter>,
  );
}

function pageOfLakes(items: unknown[], total = items.length) {
  return { items, page: 1, page_size: 100, total };
}

function resource(id: string, title: string) {
  return { id, title, resource_type: 'dataset' };
}

describe('LibraryPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    cleanup();
  });

  it('carga páginas de lagos activos y filtra recursos en el endpoint de Biblioteca', async () => {
    const firstPage = Array.from({ length: 100 }, (_, index) => ({
      id: `lake-${index}`,
      name: `Lago ${index}`,
      status: 'active',
    }));
    firstPage[0] = {
      id: 'lake-panguipulli',
      name: 'Panguipulli',
      status: 'active',
    };
    firstPage[1] = {
      id: 'lake-inactive',
      name: 'Lago inactivo',
      status: 'inactive',
    };
    mockGet.mockImplementation((path: string) => {
      if (path === 'lakes?page=1&limit=100') {
        return Promise.resolve(pageOfLakes(firstPage, 101));
      }
      if (path === 'lakes?page=2&limit=100') {
        return Promise.resolve({
          items: [
            { id: 'lake-last', name: 'Último lago', status: 'active' },
          ],
          page: 2,
          page_size: 100,
          total: 101,
        });
      }
      if (path === 'library/resources?lake_id=lake-panguipulli') {
        return Promise.resolve({ items: [resource('resource-1', 'Recurso Panguipulli')] });
      }
      return Promise.resolve({ items: [] });
    });

    const { unmount } = renderLibrary();

    const lakeSelector = await screen.findByRole('combobox', {
      name: 'Filtrar recursos por lago',
    });
    expect(await screen.findByRole('option', { name: 'Panguipulli' })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: 'Lago inactivo' })).not.toBeInTheDocument();
    expect(mockGet).toHaveBeenCalledWith(
      'lakes?page=2&limit=100',
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );

    fireEvent.change(lakeSelector, { target: { value: 'lake-panguipulli' } });

    expect(await screen.findByRole('heading', { name: 'Recurso Panguipulli' })).toBeInTheDocument();
    expect(screen.getByTestId('current-location')).toHaveTextContent(
      '/library?lake_id=lake-panguipulli',
    );
    expect(mockGet).toHaveBeenCalledWith(
      'library/resources?lake_id=lake-panguipulli',
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );

    fireEvent.click(screen.getByRole('link', { name: /Recurso Panguipulli/ }));
    expect(
      await screen.findByRole('heading', { name: 'Recurso Panguipulli' }),
    ).toBeInTheDocument();
    expect(screen.getByTestId('current-location')).toHaveTextContent(
      '/library/resource-1?lake_id=lake-panguipulli',
    );

    fireEvent.click(screen.getByRole('link', { name: 'Volver al listado' }));
    await screen.findByRole('combobox', { name: 'Filtrar recursos por lago' });
    expect(screen.getByTestId('current-location')).toHaveTextContent(
      '/library?lake_id=lake-panguipulli',
    );
    expect(screen.getByRole('combobox', { name: 'Filtrar recursos por lago' })).toHaveValue(
      'lake-panguipulli',
    );
    await waitFor(() => {
      expect(
        mockGet.mock.calls.filter(
          ([path]) => path === 'library/resources?lake_id=lake-panguipulli',
        ).length,
      ).toBeGreaterThanOrEqual(2);
    });

    unmount();
    expect(
      mockGet.mock.calls.every(([, options]) => options.signal.aborted),
    ).toBe(true);
  });

  it('el botón atrás del navegador vuelve al listado con el lago conservado', async () => {
    mockGet.mockImplementation((path: string) =>
      path.startsWith('lakes?')
        ? Promise.resolve(
            pageOfLakes([
              { id: 'lake-1', name: 'Panguipulli', status: 'active' },
            ]),
          )
        : Promise.resolve({ items: [resource('resource-1', 'Recurso uno')] }),
    );

    renderLibrary();

    fireEvent.change(
      await screen.findByRole('combobox', { name: 'Filtrar recursos por lago' }),
      { target: { value: 'lake-1' } },
    );
    fireEvent.click(await screen.findByRole('link', { name: /Recurso uno/ }));
    expect(await screen.findByRole('link', { name: 'Volver al listado' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Simular atrás del navegador' }));

    expect(await screen.findByRole('combobox', { name: 'Filtrar recursos por lago' })).toHaveValue(
      'lake-1',
    );
    expect(screen.getByTestId('current-location')).toHaveTextContent(
      '/library?lake_id=lake-1',
    );
    expect(mockGet).toHaveBeenCalledWith(
      'library/resources?lake_id=lake-1',
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );
  });

  it('limpia lake_id de la URL y recarga el listado general', async () => {
    mockGet.mockImplementation((path: string) => {
      if (path.startsWith('lakes?')) {
        return Promise.resolve(
          pageOfLakes([{ id: 'lake-1', name: 'Panguipulli', status: 'active' }]),
        );
      }
      if (path === 'library/resources?lake_id=lake-1') {
        return Promise.resolve({ items: [resource('filtered', 'Recurso filtrado')] });
      }
      if (path === 'library/resources') {
        return Promise.resolve({ items: [resource('general', 'Recurso general')] });
      }
      return Promise.resolve({ items: [] });
    });

    renderLibrary('/library?lake_id=lake-1');

    expect(await screen.findByRole('heading', { name: 'Recurso filtrado' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Limpiar filtro' }));

    expect(await screen.findByRole('heading', { name: 'Recurso general' })).toBeInTheDocument();
    expect(screen.getByTestId('current-location')).toHaveTextContent('/library');
    expect(screen.getByRole('combobox', { name: 'Filtrar recursos por lago' })).toHaveValue('');
    expect(mockGet).toHaveBeenCalledWith(
      'library/resources',
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );
  });

  it('mantiene visible Biblioteca aunque falle la carga del filtro de lagos', async () => {
    mockGet.mockImplementation((path: string) => {
      if (path.startsWith('lakes?')) {
        return Promise.reject(new Error('Servicio de lagos no disponible'));
      }
      return Promise.resolve({
        items: [resource('resource-1', 'Recurso disponible')],
      });
    });

    renderLibrary();

    expect(
      await screen.findByRole('heading', { name: 'Recurso disponible' }),
    ).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Puedes consultar Biblioteca sin filtrar.',
    );
    expect(mockGet).toHaveBeenCalledWith(
      'library/resources',
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );
  });

  it('muestra un estado vacío contextual para el lago seleccionado', async () => {
    mockGet.mockImplementation((path: string) =>
      path.startsWith('lakes?')
        ? Promise.resolve(
            pageOfLakes([{ id: 'lake-1', name: 'Panguipulli', status: 'active' }]),
          )
        : Promise.resolve({ items: [] }),
    );

    renderLibrary();

    fireEvent.change(
      await screen.findByRole('combobox', { name: 'Filtrar recursos por lago' }),
      { target: { value: 'lake-1' } },
    );

    expect(
      await screen.findByText('No hay recursos visibles vinculados a Panguipulli.'),
    ).toBeInTheDocument();
  });

  it('expone error al usuario cuando falla la consulta de recursos', async () => {
    mockGet.mockImplementation((path: string) =>
      path.startsWith('lakes?')
        ? Promise.resolve(pageOfLakes([]))
        : Promise.reject(new Error('API de Biblioteca no disponible')),
    );

    renderLibrary();

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'API de Biblioteca no disponible',
    );
  });
});
