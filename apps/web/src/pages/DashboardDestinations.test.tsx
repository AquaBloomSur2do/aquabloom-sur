import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Dashboard } from './Dashboard';
import { LakesList } from './LakesList';
import { StationsList } from './StationsList';

const { mockGet } = vi.hoisted(() => ({ mockGet: vi.fn() }));

vi.mock('../services/apiClient', () => ({
  apiClient: { get: mockGet },
}));

vi.mock('../contexts/useAuth', () => ({
  useAuth: () => ({
    user: { app_metadata: { role: 'administrador' }, memberships: [] },
  }),
}));

describe('Dashboard destinations', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    cleanup();
  });

  it('sends each dashboard card to its matching page', () => {
    mockGet.mockReturnValue(new Promise(() => {}));
    render(
      <MemoryRouter>
        <Dashboard />
      </MemoryRouter>,
    );

    expect(screen.getByRole('link', { name: /ver lagos/i })).toHaveAttribute(
      'href',
      '/lakes',
    );
    expect(
      screen.getByRole('link', { name: /ver estaciones/i }),
    ).toHaveAttribute('href', '/stations');
    expect(
      screen.getByRole('link', { name: /administrar usuarios/i }),
    ).toHaveAttribute('href', '/organizations');
    expect(
      screen.queryByRole('link', { name: /ir al catálogo/i }),
    ).not.toBeInTheDocument();
  });

  it('muestra los conteos reales de /dashboard/summary y no valores fijos', async () => {
    mockGet.mockImplementation((path: string) => {
      if (path === 'dashboard/summary') {
        return Promise.resolve({
          active_lakes_count: 3,
          active_stations_count: 11,
          visible_organizations_count: 2,
        });
      }
      if (path === 'dashboard/profiles') {
        return Promise.resolve([{ id: 'p-1' }, { id: 'p-2' }, { id: 'p-3' }, { id: 'p-4' }]);
      }
      return Promise.resolve({ items: [] });
    });

    render(
      <MemoryRouter>
        <Dashboard />
      </MemoryRouter>,
    );

    const card = (title: string) =>
      screen.getByRole('heading', { name: title }).closest('.dashboard-card');
    expect(await screen.findByText('11')).toBeInTheDocument();
    await waitFor(() =>
      expect(card('Usuarios registrados')).toHaveTextContent('4'),
    );
    expect(card('Lagos activos')).toHaveTextContent('3');
    expect(card('Estaciones activas')).toHaveTextContent('11');
    expect(card('Organizaciones')).toHaveTextContent('2');
    expect(screen.queryByText('14')).not.toBeInTheDocument();
    expect(mockGet).toHaveBeenCalledWith('dashboard/summary');
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
  });

  it('la cobertura muestra los lagos con el último registro subido', async () => {
    mockGet.mockImplementation((path: string) => {
      if (path === 'dashboard/lake-activity?limit=5') {
        return Promise.resolve([
          {
            id: 'lake-2',
            name: 'Lago Reciente',
            region: 'Los Ríos',
            status: 'active',
            active_stations_count: 1,
            last_activity_at: '2026-11-30T15:00:00Z',
            last_activity_source: 'sample',
          },
          {
            id: 'lake-1',
            name: 'Lago Sin Datos',
            region: 'Los Lagos',
            status: 'active',
            active_stations_count: 0,
            last_activity_at: null,
            last_activity_source: null,
          },
        ]);
      }
      return new Promise(() => {});
    });

    render(
      <MemoryRouter>
        <Dashboard />
      </MemoryRouter>,
    );

    const recent = await screen.findByRole('link', { name: /Lago Reciente/ });
    expect(recent).toHaveAttribute('href', '/lakes/lake-2');
    expect(recent).toHaveTextContent('1 estación activa');
    expect(recent).toHaveTextContent(/Muestra · 30.*nov.*2026/i);
    expect(screen.getByRole('link', { name: /Lago Sin Datos/ })).toHaveTextContent(
      'Sin registros',
    );
    const coverage = screen.getAllByRole('link').filter((link) =>
      link.classList.contains('coverage-row'),
    );
    expect(coverage.map((link) => link.getAttribute('href'))).toEqual([
      '/lakes/lake-2',
      '/lakes/lake-1',
    ]);
  });

  it('muestra el acceso al formulario de creación desde el catálogo', () => {
    render(
      <MemoryRouter>
        <LakesList />
      </MemoryRouter>,
    );

    expect(screen.getByRole('link', { name: /registrar lago/i })).toHaveAttribute(
      'href',
      '/lakes/new',
    );
  });

  it('muestra estaciones activas junto al lago correspondiente', async () => {
    mockGet.mockImplementation((path: string) => {
      if (path === 'lakes?page=1&limit=100') {
        return Promise.resolve({
          items: [{ id: 'lake-1', name: 'Lago Uno', region: 'Los Ríos' }],
        });
      }
      return Promise.resolve([
        {
          id: 'station-1',
          lake_id: 'lake-1',
          code: 'EST-01',
          name: 'Estación Centro',
          status: 'active',
        },
      ]);
    });

    render(
      <MemoryRouter>
        <StationsList />
      </MemoryRouter>,
    );

    expect(await screen.findByText('Estación Centro')).toBeInTheDocument();
    expect(screen.getByText('Lago Uno')).toBeInTheDocument();
  });

});