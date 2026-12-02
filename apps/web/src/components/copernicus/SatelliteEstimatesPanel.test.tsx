import '@testing-library/jest-dom/vitest';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '../../services/apiClient';
import type {
  AcquisitionJob,
  AcquisitionStatus,
  EstimatePoint,
} from '../../types/copernicus';
import {
  POLL_INTERVAL_MS,
  SatelliteEstimatesPanel,
} from './SatelliteEstimatesPanel';

const api = vi.hoisted(() => ({
  acquisitionStatus: vi.fn(),
  listJobs: vi.fn(),
  satelliteEstimates: vi.fn(),
  createJob: vi.fn(),
}));

vi.mock('../../services/copernicus', async (importOriginal) => {
  const original =
    await importOriginal<typeof import('../../services/copernicus')>();
  return { ...original, copernicusApi: { ...original.copernicusApi, ...api } };
});

const status = (
  overrides: Partial<AcquisitionStatus> = {}
): AcquisitionStatus => ({
  available: true,
  can_request: true,
  reason: null,
  max_period_days: 31,
  max_scenes_per_station: 3,
  max_jobs_per_account_per_day: 4,
  request_key: 'key-1',
  suggested_start_date: '2026-11-26',
  suggested_end_date: '2026-12-02',
  ...overrides,
});

const job = (overrides: Partial<AcquisitionJob> = {}): AcquisitionJob => ({
  id: 'job-1',
  lake_id: 'lake-1',
  start_date: '2026-11-26',
  end_date: '2026-12-02',
  status: 'queued',
  created_at: '2026-12-02T12:00:00Z',
  finished_at: null,
  error_code: null,
  summary: null,
  ...overrides,
});

const estimate: EstimatePoint = {
  id: 'est-1',
  lake_id: 'lake-1',
  point_id: '09422003-3',
  value: 1.498155848986036,
  unit: 'µg/L',
  variable: 'chlorophyll-a',
  observed_at: '2026-11-28T14:53:49Z',
  status: 'experimental',
  scene_id: 'S2C_MSIL2A_20261128T143741_N0513_R096_T18HYB_20261128T174610.SAFE',
  warnings: [],
  source: 'satellite_acquisition',
  outside_training_range: true,
};

describe('SatelliteEstimatesPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.listJobs.mockResolvedValue([]);
    api.satelliteEstimates.mockResolvedValue([]);
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  it('sin worker activo solo informa y no ofrece pedir descargas', async () => {
    api.acquisitionStatus.mockResolvedValue(
      status({ available: false, reason: 'disabled' })
    );

    render(<SatelliteEstimatesPanel lakeId="lake-1" role="administrador" />);

    expect(
      await screen.findByText(/no está activo en este servidor/)
    ).toBeInTheDocument();
    expect(screen.getByText('Worker inactivo')).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Solicitar estimaciones' })
    ).not.toBeInTheDocument();
    expect(screen.getByText(/Todavía no hay estimaciones/)).toBeInTheDocument();
  });

  it('un auditor ve los resultados pero no el formulario', async () => {
    api.acquisitionStatus.mockResolvedValue(status({ can_request: false }));
    api.satelliteEstimates.mockResolvedValue([estimate]);

    render(<SatelliteEstimatesPanel lakeId="lake-1" role="auditor" />);

    expect(await screen.findByText('1.50 µg/L')).toBeInTheDocument();
    expect(screen.getByText('09422003-3')).toBeInTheDocument();
    expect(screen.getByText('S2C · T18HYB')).toHaveAttribute(
      'title',
      estimate.scene_id
    );
    expect(screen.getByText('Fuera del rango de ajuste')).toBeInTheDocument();
    expect(
      screen.getByText(/Tu rol puede consultar resultados/)
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Solicitar estimaciones' })
    ).not.toBeInTheDocument();
  });

  it('pide la descarga con la clave de solicitud y sigue el trabajo hasta que termina', async () => {
    const user = userEvent.setup({
      advanceTimers: (ms) => vi.advanceTimersByTime(ms),
    });
    vi.useFakeTimers({ shouldAdvanceTime: true });
    api.acquisitionStatus.mockResolvedValue(status());
    api.createJob.mockResolvedValue(job());

    render(<SatelliteEstimatesPanel lakeId="lake-1" role="investigador" />);
    const submit = await screen.findByRole('button', {
      name: 'Solicitar estimaciones',
    });
    expect(screen.getByLabelText('Desde')).toHaveValue('2026-11-26');

    api.listJobs.mockResolvedValue([job({ status: 'running' })]);
    await user.click(submit);

    expect(api.createJob).toHaveBeenCalledWith(
      'lake-1',
      '2026-11-26',
      '2026-12-02',
      'key-1'
    );
    expect(await screen.findByText(/Solicitud enviada/)).toBeInTheDocument();
    expect(await screen.findByText('Procesando')).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Solicitar estimaciones' })
    ).toBeDisabled();

    api.listJobs.mockResolvedValue([
      job({
        status: 'succeeded',
        summary: {
          estimates_created: 1,
          quality_rejected: 2,
          already_available: 0,
        },
      }),
    ]);
    api.satelliteEstimates.mockResolvedValue([estimate]);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS);
    });

    expect(await screen.findByText('Terminado')).toBeInTheDocument();
    expect(
      screen.getByText('1 estimaciones nuevas · 2 rechazadas por calidad')
    ).toBeInTheDocument();
    expect(screen.getByText('1.50 µg/L')).toBeInTheDocument();
  });

  it('muestra el motivo de un trabajo fallido y el error de una solicitud rechazada', async () => {
    const user = userEvent.setup();
    api.acquisitionStatus.mockResolvedValue(status());
    api.listJobs.mockResolvedValue([
      job({ status: 'failed', error_code: 'station_count_limit' }),
    ]);
    api.createJob.mockRejectedValue(
      new ApiError({ message: 'Has alcanzado el límite diario.', status: 429 })
    );

    render(<SatelliteEstimatesPanel lakeId="lake-1" role="supervisor" />);

    expect(
      await screen.findByText(/no tiene estaciones activas/)
    ).toBeInTheDocument();
    await user.click(
      screen.getByRole('button', { name: 'Solicitar estimaciones' })
    );
    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent('límite diario')
    );
    expect(api.acquisitionStatus).toHaveBeenCalledTimes(2);
  });

  it('tras un error de red reintenta con la misma clave de solicitud', async () => {
    const user = userEvent.setup();
    api.acquisitionStatus.mockResolvedValue(status({ request_key: 'key-1' }));
    api.createJob
      .mockRejectedValueOnce(
        new ApiError({
          message: 'Error de red',
          status: 0,
          isNetworkError: true,
        })
      )
      .mockResolvedValueOnce(job());

    render(<SatelliteEstimatesPanel lakeId="lake-1" role="investigador" />);
    const submit = await screen.findByRole('button', {
      name: 'Solicitar estimaciones',
    });
    api.acquisitionStatus.mockResolvedValue(status({ request_key: 'key-2' }));

    await user.click(submit);
    expect(await screen.findByRole('alert')).toHaveTextContent('Error de red');
    expect(api.acquisitionStatus).toHaveBeenCalledTimes(1);

    await user.click(
      screen.getByRole('button', { name: 'Solicitar estimaciones' })
    );
    expect(api.createJob).toHaveBeenLastCalledWith(
      'lake-1',
      '2026-11-26',
      '2026-12-02',
      'key-1'
    );
  });
});
