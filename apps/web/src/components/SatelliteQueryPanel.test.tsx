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
});
