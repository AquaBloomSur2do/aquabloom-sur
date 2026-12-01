import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { SatelliteQueryPanel } from './SatelliteQueryPanel';
import { apiClient } from '../services/apiClient';

vi.mock('../services/apiClient', () => ({
  apiClient: {
    get: vi.fn(),
  },
}));

const mockedApiClientGet = apiClient.get as ReturnType<typeof vi.fn>;

describe('SatelliteQueryPanel', () => {
  const mockLakeId = 'lago-123';

  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(cleanup);

  it('muestra estado de carga inicial', () => {
    mockedApiClientGet.mockImplementation(() => new Promise(() => {}));
    render(<SatelliteQueryPanel lakeId={mockLakeId} />);
    expect(screen.getByRole('status').textContent).toMatch(/cargando/i);
  });

  it('muestra error, sin romper la vista, si la respuesta no trae items', async () => {
    mockedApiClientGet.mockResolvedValueOnce({ id: 'lake-1', name: 'No es un listado' });
    render(<SatelliteQueryPanel lakeId={mockLakeId} />);

    await waitFor(() => {
      expect(screen.getByRole('alert')).toBeTruthy();
    });
    expect(mockedApiClientGet).toHaveBeenCalledWith(
      expect.stringMatching(/^scenes\?lake_id=/)
    );
  });

  it('muestra mensaje vacío cuando no hay resultados', async () => {
    mockedApiClientGet.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 100 });
    render(<SatelliteQueryPanel lakeId={mockLakeId} />);
    
    await waitFor(() => {
      expect(screen.getByText(/no se encontraron escenas/i)).toBeTruthy();
    });
  });

  it('muestra error y permite reintentar la consulta con éxito', async () => {
    const user = userEvent.setup();
    mockedApiClientGet
      .mockRejectedValueOnce(new Error('Network error'))
      .mockResolvedValueOnce({
        items: [{ id: 'escena-1', lake_id: mockLakeId, acquisition_date: '2026-10-28', cloud_coverage: 5 }],
        total: 1,
        page: 1,
        page_size: 100,
      });

    render(<SatelliteQueryPanel lakeId={mockLakeId} />);

    await waitFor(() => {
      expect(screen.getByRole('alert')).toBeTruthy();
    });

    const retryButton = screen.getByRole('button', { name: /reintentar/i });
    await user.click(retryButton);

    await waitFor(() => {
      expect(mockedApiClientGet).toHaveBeenCalledTimes(2);
      expect(screen.getByText(/escena-1/i)).toBeTruthy();
    });
  });

  it('con la respuesta real de GET /scenes (sin nubosidad) no inventa "Descartado" ni "%"', async () => {
    mockedApiClientGet.mockResolvedValue({
      items: [
        {
          id: '72f8e867-c9e0-492f-bf2a-f9c0a510f210',
          lake_id: mockLakeId,
          scene_identifier: 'S2B_MSIL2A_20261111',
          acquisition_date: '2026-11-11',
          created_at: '2026-12-01T21:59:15.571006Z',
        },
        {
          id: '0b6a1c55-1111-4c2e-9a77-3f0d2d1e9a10',
          lake_id: mockLakeId,
          scene_identifier: 'S2A_MSIL2A_20261028',
          acquisition_date: '2026-10-28',
          created_at: '2026-12-01T21:59:16.000000Z',
        },
      ],
      page: 1,
      page_size: 100,
      total: 2,
    });
    const { container } = render(<SatelliteQueryPanel lakeId={mockLakeId} />);

    await waitFor(() => {
      expect(screen.getByText('Escena S2B_MSIL2A_20261111')).toBeTruthy();
    });
    expect(screen.getByText('Escena S2A_MSIL2A_20261028')).toBeTruthy();
    expect(screen.getAllByText('Nubosidad no disponible')).toHaveLength(2);
    expect(container.textContent).not.toMatch(/descartado/i);
    expect(container.textContent).not.toContain('%');
    expect(container.textContent).not.toContain('72f8e867-c9e0-492f-bf2a-f9c0a510f210');
  });

  it('si la escena trae nubosidad, muestra la insignia y el porcentaje', async () => {
    mockedApiClientGet.mockResolvedValue({
      items: [
        {
          id: 'escena-nubosa',
          lake_id: mockLakeId,
          scene_identifier: 'S2A_NUBOSA',
          acquisition_date: '2026-10-01',
          created_at: '2026-10-02T00:00:00Z',
          cloud_cover_percentage: 45,
        },
      ],
      page: 1,
      page_size: 100,
      total: 1,
    });
    render(<SatelliteQueryPanel lakeId={mockLakeId} />);

    await waitFor(() => {
      expect(screen.getByText('45%')).toBeTruthy();
    });
    expect(screen.getByText(/nuboso/i)).toBeTruthy();
    expect(screen.queryByText('Nubosidad no disponible')).toBeNull();
  });
});
