import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LakesList } from './LakesList';
import { LAKES_PAGE_SIZE } from '../services/lakesCatalog';
import { apiClient } from '../services/apiClient';

vi.mock('../services/apiClient', () => ({
  apiClient: {
    get: vi.fn(),
  },
}));

vi.mock('../contexts/useAuth', () => ({
  useAuth: () => ({
    user: {
      app_metadata: { role: 'administrador' },
    },
  }),
}));

afterEach(cleanup);

describe('LakesList', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('muestra Panguipulli con un acceso al detalle', async () => {
    vi.mocked(apiClient.get).mockResolvedValueOnce([
      {
        id: 'lake-panguipulli',
        name: 'Panguipulli',
        region: 'Los Ríos',
        status: 'active',
        station_count: 2,
      },
    ]);

    render(
      <MemoryRouter>
        <LakesList />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByText('Panguipulli')).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: 'Ver detalle del lago Panguipulli' })).toBeInTheDocument();
  });

  it('carga todas las páginas: el buscador y el resumen usan el catálogo completo', async () => {
    // 102 lagos activos: 100 en la primera página y 2 en la segunda.
    const firstPage = Array.from({ length: LAKES_PAGE_SIZE }, (_, index) => ({
      id: `lake-${index}`,
      name: `Lago ${String(index).padStart(3, '0')}`,
      region: index % 2 === 0 ? 'Los Ríos' : 'La Araucanía',
      status: 'active',
      stations_count: 2,
    }));
    const secondPage = [
      {
        id: 'lake-villarrica',
        name: 'Villarrica',
        region: 'Los Lagos',
        status: 'active',
        stations_count: 3,
      },
      {
        id: 'lake-ranco',
        name: 'Ranco',
        region: 'Los Ríos',
        status: 'active',
        stations_count: 1,
      },
    ];
    vi.mocked(apiClient.get)
      .mockResolvedValueOnce({ items: firstPage, page: 1, page_size: 100, total: 102 })
      .mockResolvedValueOnce({ items: secondPage, page: 2, page_size: 100, total: 102 });

    render(
      <MemoryRouter>
        <LakesList />
      </MemoryRouter>,
    );

    await screen.findByText('Villarrica');
    expect(apiClient.get).toHaveBeenNthCalledWith(1, 'lakes?page=1&limit=100');
    expect(apiClient.get).toHaveBeenNthCalledWith(2, 'lakes?page=2&limit=100');
    expect(apiClient.get).toHaveBeenCalledTimes(2);

    const summary = within(
      screen.getByRole('heading', { name: 'Resumen del catálogo' }).closest('section')!,
    );
    expect(summary.getByText('Total de lagos').nextElementSibling).toHaveTextContent('102');
    // 100 × 2 + 3 + 1
    expect(summary.getByText('Estaciones totales').nextElementSibling).toHaveTextContent('204');
    expect(summary.getByText('Regiones').nextElementSibling).toHaveTextContent('3');

    fireEvent.change(screen.getByPlaceholderText('Buscar por nombre o región...'), {
      target: { value: 'villarrica' },
    });
    expect(
      screen.getByRole('button', { name: 'Ver detalle del lago Villarrica' }),
    ).toBeInTheDocument();
    expect(screen.queryByText('Lago 000')).not.toBeInTheDocument();
    expect(screen.queryByText(/Ningún lago coincide/)).not.toBeInTheDocument();
  });

  it('el resumen usa el total de la API aunque la respuesta sea una sola página', async () => {
    vi.mocked(apiClient.get).mockResolvedValueOnce({
      items: [
        { id: 'a', name: 'Panguipulli', region: 'Los Ríos', status: 'active', stations_count: 2 },
      ],
      page: 1,
      page_size: 100,
      total: 1,
    });

    render(
      <MemoryRouter>
        <LakesList />
      </MemoryRouter>,
    );

    await screen.findByText('Panguipulli');
    expect(apiClient.get).toHaveBeenCalledTimes(1);
    expect(screen.getByText('Total de lagos').nextElementSibling).toHaveTextContent('1');
  });
});
