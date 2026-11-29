import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LibraryPage } from './LibraryPage';

const { mockGet } = vi.hoisted(() => ({ mockGet: vi.fn() }));

vi.mock('../services/apiClient', async (importOriginal) => {
  const original = await importOriginal<typeof import('../services/apiClient')>();
  return { ...original, apiClient: { ...original.apiClient, get: mockGet } };
});

vi.mock('../services/executions', () => ({
  getActiveOrganizationId: vi.fn().mockResolvedValue('org-1'),
}));

function libraryResource(id: string, title: string) {
  return {
    id,
    owner_organization_id: 'org-1',
    title,
    resource_type: 'dataset',
    lake_id: null,
    visibility: 'private' as const,
    created_at: '2026-11-29T00:00:00Z',
    version: null,
  };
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
        return Promise.resolve({
          items: firstPage,
          page: 1,
          page_size: 100,
          total: 101,
        });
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
        return Promise.resolve({
          items: [
            libraryResource('resource-1', 'Recurso Panguipulli'),
          ],
          page: 1,
          page_size: 10,
          total: 1,
        });
      }
      return Promise.resolve({ items: [], page: 1, page_size: 10, total: 0 });
    });

    const { unmount } = render(<LibraryPage />);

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
    expect(mockGet).toHaveBeenCalledWith(
      'library/resources?lake_id=lake-panguipulli',
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );

    unmount();
    await waitFor(() => {
      expect(
        mockGet.mock.calls.every(([, options]) => options.signal.aborted),
      ).toBe(true);
    });
  });

  it('mantiene visible Biblioteca aunque falle la carga del filtro de lagos', async () => {
    mockGet.mockImplementation((path: string) => {
      if (path.startsWith('lakes?')) {
        return Promise.reject(new Error('Servicio de lagos no disponible'));
      }
      return Promise.resolve({
        items: [
          libraryResource('resource-1', 'Recurso disponible'),
        ],
        page: 1,
        page_size: 10,
        total: 1,
      });
    });

    render(<LibraryPage />);

    expect(
      await screen.findByRole('heading', { name: 'Recurso disponible' }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('alert'),
    ).toHaveTextContent('Puedes consultar Biblioteca sin filtrar.');
    expect(mockGet).toHaveBeenCalledWith(
      'library/resources',
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );
  });

  it('muestra un estado vacío contextual para el lago seleccionado', async () => {
    mockGet.mockImplementation((path: string) => {
      if (path === 'lakes?page=1&limit=100') {
        return Promise.resolve({
          items: [{ id: 'lake-1', name: 'Panguipulli', status: 'active' }],
          page: 1,
          page_size: 100,
          total: 1,
        });
      }
      return Promise.resolve({ items: [], page: 1, page_size: 10, total: 0 });
    });

    render(<LibraryPage />);

    fireEvent.change(
      await screen.findByRole('combobox', { name: 'Filtrar recursos por lago' }),
      { target: { value: 'lake-1' } },
    );

    expect(await screen.findByRole('status')).toHaveTextContent(
      'No hay recursos visibles vinculados a Panguipulli.',
    );
  });

  it('expone error al usuario cuando falla la consulta de recursos', async () => {
    mockGet.mockImplementation((path: string) =>
      path.startsWith('lakes?')
        ? Promise.resolve({
            items: [],
            page: 1,
            page_size: 100,
            total: 0,
          })
        : Promise.reject(new Error('API de Biblioteca no disponible')),
    );

    render(<LibraryPage />);

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'API de Biblioteca no disponible',
    );
  });
});
