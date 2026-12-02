import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { StationsList } from './StationsList';

const { mockGet } = vi.hoisted(() => ({ mockGet: vi.fn() }));

vi.mock('../services/apiClient', () => ({ apiClient: { get: mockGet } }));

const STATIONS: Record<string, Array<Record<string, string>>> = {
  'lake-1': [
    { id: 's-1', lake_id: 'lake-1', code: 'EST-01', name: 'Bahía Norte', status: 'active' },
    { id: 's-2', lake_id: 'lake-1', code: 'EST-02', name: 'Muelle Viejo', status: 'inactive' },
  ],
  'lake-2': [
    { id: 's-3', lake_id: 'lake-2', code: 'EST-03', name: 'Desembocadura', status: 'active' },
  ],
};

function rowsNames() {
  const table = screen.getByRole('table');
  return within(table)
    .getAllByRole('row')
    .slice(1)
    .map((row) => within(row).getAllByRole('cell')[0].textContent);
}

describe('StationsList: filtro por estado', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockGet.mockImplementation((path: string) => {
      if (path === 'lakes?page=1&limit=100') {
        return Promise.resolve({
          items: [
            { id: 'lake-1', name: 'Lago Uno', region: 'Los Ríos' },
            { id: 'lake-2', name: 'Lago Dos', region: 'Los Lagos' },
          ],
          total: 2,
        });
      }
      const lakeId = path.split('/')[1];
      return Promise.resolve(STATIONS[lakeId] ?? []);
    });
  });

  afterEach(cleanup);

  it('consulta todas las estaciones sin filtrar en la API', async () => {
    render(
      <MemoryRouter>
        <StationsList />
      </MemoryRouter>,
    );
    await screen.findByText('Bahía Norte');
    expect(mockGet).toHaveBeenCalledWith('lakes/lake-1/stations');
    expect(mockGet).toHaveBeenCalledWith('lakes/lake-2/stations');
  });

  it('filtra activas (por defecto), inactivas y todas, con su conteo', async () => {
    render(
      <MemoryRouter>
        <StationsList />
      </MemoryRouter>,
    );
    await screen.findByText('Bahía Norte');

    const activeButton = screen.getByRole('button', { name: 'Activas (2)' });
    expect(activeButton).toHaveAttribute('aria-pressed', 'true');
    expect(rowsNames()).toEqual(['Bahía Norte', 'Desembocadura']);

    fireEvent.click(screen.getByRole('button', { name: 'Inactivas (1)' }));
    expect(screen.getByRole('button', { name: 'Inactivas (1)' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(rowsNames()).toEqual(['Muelle Viejo']);
    expect(screen.getByText('Inactiva', { selector: 'span.badge' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Todas (3)' }));
    expect(rowsNames()).toEqual(['Bahía Norte', 'Muelle Viejo', 'Desembocadura']);
  });

  it('muestra un mensaje cuando el filtro no tiene estaciones', async () => {
    mockGet.mockImplementation((path: string) =>
      path.startsWith('lakes?')
        ? Promise.resolve({ items: [{ id: 'lake-2', name: 'Lago Dos', region: 'Los Lagos' }], total: 1 })
        : Promise.resolve(STATIONS['lake-2']),
    );
    render(
      <MemoryRouter>
        <StationsList />
      </MemoryRouter>,
    );
    await screen.findByText('Desembocadura');

    fireEvent.click(screen.getByRole('button', { name: 'Inactivas (0)' }));
    expect(screen.getByRole('status')).toHaveTextContent(
      'No hay estaciones inactivas registradas.',
    );
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
  });
});
