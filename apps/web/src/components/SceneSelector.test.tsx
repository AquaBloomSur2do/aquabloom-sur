import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError, apiClient } from '../services/apiClient';
import { SceneSelector } from './SceneSelector';

vi.mock('../services/apiClient', async (importOriginal) => {
  const original = await importOriginal<typeof import('../services/apiClient')>();
  return { ...original, apiClient: { ...original.apiClient, get: vi.fn(), post: vi.fn() } };
});

const scene = {
  id: 'scene-1',
  lake_id: 'lake-1',
  scene_identifier: 'S2A_20260320',
  acquisition_date: '2026-03-20',
  created_at: '2026-03-20T10:00:00Z',
  provider: 'Copernicus Data Space',
  external_id: 'S2A_MSIL2A_20260320',
  cloud_cover: 4.2,
  status: 'processed',
};

describe('SceneSelector', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    cleanup();
  });

  it('filters registered scenes and allows selecting one', async () => {
    vi.mocked(apiClient.get).mockResolvedValueOnce({
      items: [scene],
      page: 1,
      page_size: 20,
      total: 1,
    });

    render(<SceneSelector lakeId="lake-1" />);
    fireEvent.change(screen.getByLabelText('Desde'), {
      target: { value: '2026-03-01' },
    });
    fireEvent.change(screen.getByLabelText('Hasta'), {
      target: { value: '2026-03-31' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Buscar escenas' }));

    expect(await screen.findByText('S2A_20260320')).toBeInTheDocument();
    expect(apiClient.get).toHaveBeenCalledWith(
      'lakes/lake-1/scenes?start_date=2026-03-01&end_date=2026-03-31&page=1&page_size=20',
      expect.objectContaining({ signal: expect.any(AbortSignal) })
    );

    fireEvent.click(
      screen.getByRole('radio', { name: 'Seleccionar escena S2A_20260320' })
    );
    expect(
      screen.getByText('Escena seleccionada: S2A_20260320 (2026-03-20)')
    ).toBeInTheDocument();
    expect(screen.getByText('Copernicus Data Space')).toBeInTheDocument();
    expect(screen.getByText('S2A_MSIL2A_20260320')).toBeInTheDocument();
    expect(screen.getByText('4.2%')).toBeInTheDocument();
    expect(screen.getByText('processed')).toBeInTheDocument();
    expect(
      screen.getByRole('note', { name: 'Advertencia sobre uso científico' })
    ).toHaveTextContent(
      'Advertencia: Este insumo muestra procedencia pero no se presenta como un dato científico validado.'
    );
  });

  it('rejects reversed dates without calling the API', async () => {
    render(<SceneSelector lakeId="lake-1" />);
    fireEvent.change(screen.getByLabelText('Desde'), {
      target: { value: '2026-03-31' },
    });
    fireEvent.change(screen.getByLabelText('Hasta'), {
      target: { value: '2026-03-01' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Buscar escenas' }));

    expect(
      await screen.findByRole('alert')
    ).toHaveTextContent('La fecha inicial debe ser anterior o igual a la fecha final.');
    expect(apiClient.get).not.toHaveBeenCalled();
  });

  it('surfaces API errors and lets the user retry', async () => {
    vi.mocked(apiClient.get)
      .mockRejectedValueOnce(new Error('Network error'))
      .mockResolvedValueOnce({
        items: [scene],
        page: 1,
        page_size: 20,
        total: 1,
      });

    render(<SceneSelector lakeId="lake-1" />);
    fireEvent.change(screen.getByLabelText('Desde'), {
      target: { value: '2026-03-01' },
    });
    fireEvent.change(screen.getByLabelText('Hasta'), {
      target: { value: '2026-03-31' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Buscar escenas' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'No se pudieron cargar las escenas registradas.'
    );
    fireEvent.click(screen.getByRole('button', { name: 'Reintentar' }));

    await waitFor(() => {
      expect(screen.getByText('S2A_20260320')).toBeInTheDocument();
    });
  });

  describe('registro de escenas', () => {
    const page = (items: unknown[]) => ({ items, page: 1, page_size: 20, total: items.length });

    const search = (desde: string, hasta: string) => {
      fireEvent.change(screen.getByLabelText('Desde'), { target: { value: desde } });
      fireEvent.change(screen.getByLabelText('Hasta'), { target: { value: hasta } });
      fireEvent.click(screen.getByRole('button', { name: 'Buscar escenas' }));
    };

    const register = (identifier: string, date: string) => {
      fireEvent.change(screen.getByLabelText('Identificador Sentinel-2 L2A'), {
        target: { value: identifier },
      });
      fireEvent.change(screen.getByLabelText('Fecha de Captura'), { target: { value: date } });
      fireEvent.click(screen.getByRole('button', { name: 'Registrar escena' }));
    };

    it('no muestra el alta sin permiso de catálogo', () => {
      render(<SceneSelector lakeId="lake-1" />);
      expect(screen.queryByRole('heading', { name: 'Registrar nueva escena' })).not.toBeInTheDocument();
    });

    it('guarda la escena en la API y la muestra al estar dentro del rango buscado', async () => {
      const created = { ...scene, id: 'scene-2', scene_identifier: 'S2B_20260325', acquisition_date: '2026-03-25' };
      vi.mocked(apiClient.get)
        .mockResolvedValueOnce(page([scene]))
        .mockResolvedValueOnce(page([scene, created]));
      vi.mocked(apiClient.post).mockResolvedValueOnce(created);

      render(<SceneSelector lakeId="lake-1" canRegisterScenes />);
      search('2026-03-01', '2026-03-31');
      await screen.findByText('S2A_20260320');

      register('S2B_20260325', '2026-03-25');

      expect(await screen.findByText('S2B_20260325')).toBeInTheDocument();
      expect(apiClient.post).toHaveBeenCalledWith('lakes/lake-1/scenes', {
        scene_identifier: 'S2B_20260325',
        acquisition_date: '2026-03-25',
      });
      expect(apiClient.get).toHaveBeenCalledTimes(2);
      expect(screen.getByText(/Escena S2B_20260325 registrada. La lista se actualizó./)).toBeInTheDocument();
    });

    it('fuera del rango buscado avisa qué fechas usar y no recarga', async () => {
      vi.mocked(apiClient.get).mockResolvedValueOnce(page([scene]));
      vi.mocked(apiClient.post).mockResolvedValueOnce({});

      render(<SceneSelector lakeId="lake-1" canRegisterScenes />);
      search('2026-03-01', '2026-03-31');
      await screen.findByText('S2A_20260320');

      register('S2B_20260410', '2026-04-10');

      expect(
        await screen.findByText(/Búscala con un rango que incluya el 2026-04-10/),
      ).toBeInTheDocument();
      expect(apiClient.get).toHaveBeenCalledTimes(1);
    });

    it('muestra el conflicto 409 de identificador duplicado', async () => {
      vi.mocked(apiClient.post).mockRejectedValueOnce(
        new ApiError({ message: 'Conflict', status: 409 }),
      );

      render(<SceneSelector lakeId="lake-1" canRegisterScenes />);
      register('S2A_20260320', '2026-03-20');

      expect(await screen.findByRole('alert')).toHaveTextContent(
        'El lago ya tiene una escena con ese identificador.',
      );
    });
  });
});
