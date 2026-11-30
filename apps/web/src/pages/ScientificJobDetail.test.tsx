import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { StrictMode } from 'react';
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router-dom';
import { executionsService } from '../services/executions';
import { ApiError } from '../services/apiClient';
import BaseMap from '../components/Map/BaseMap';
import { ScientificJobDetail } from './ScientificJobDetail';
import type { JobStatusResponse } from '../services/executions';

// --- S3-37: helpers de reintento seguro -------------------------------------
function queuedJob(jobId: string): JobStatusResponse {
  return {
    job_id: jobId,
    job_type: 'training',
    status: 'queued',
    config: {},
    result: null,
    dataset_version_id: null,
    model_version_id: null,
    requested_by: null,
    error_message: null,
    created_at: '2026-11-22T12:00:00Z',
    started_at: null,
    completed_at: null,
    updated_at: null,
  };
}

function completedJob(jobId: string): JobStatusResponse {
  return {
    ...queuedJob(jobId),
    status: 'completed',
    completed_at: '2026-11-22T12:00:02Z',
    result: {
      model: 'baseline',
      prediction_value: 15.0,
      predictions: [15.0],
      metrics: { mae: 1.5, rmse: 2.5 },
    },
  };
}

function temporaryFailure(correlationId: string): ApiError {
  return new ApiError({
    message: 'Servicio no disponible',
    status: 503,
    code: 'SERVICE_UNAVAILABLE',
    correlationId,
  });
}

const pending = () => new Promise<never>(() => {});

function NavigateTo({ to }: { to: string }) {
  const navigate = useNavigate();
  return (
    <button type="button" onClick={() => navigate(to)}>
      Ir a {to}
    </button>
  );
}

/** El reintento manual conserva la ficha: sin pantalla de carga ni ficha vacía. */
function expectRetryKeepsJobVisible(jobId: string) {
  expect(screen.getByText(jobId, { selector: '.code-pill' })).toBeInTheDocument();
  expect(screen.getByText('En cola')).toBeInTheDocument();
  expect(screen.queryByText('Cargando detalle del trabajo...')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Reintentando...' })).toBeDisabled();
  expect(screen.getByRole('alert')).toHaveAttribute('aria-busy', 'true');
}

vi.mock('../services/executions', () => ({
  executionsService: {
    getJobStatus: vi.fn(),
  },
}));

vi.mock('../components/Map/BaseMap', () => ({
  default: vi.fn(() => <div data-testid="base-map" />),
}));

describe('ScientificJobDetail', () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
    // clearAllMocks no descarta colas mock*Once sin consumir: evita que un
    // fallo contamine las pruebas siguientes.
    vi.mocked(executionsService.getJobStatus).mockReset();
    vi.useRealTimers();
  });

  it('muestra métricas MAE y RMSE, modelo baseline, versión, estado y advertencias en entrenamiento', async () => {
    vi.mocked(executionsService.getJobStatus).mockResolvedValue({
      job_id: 'job-train-161',
      job_type: 'training',
      status: 'completed',
      config: {
        dataset_id: 'dataset-1',
        version_id: 'version-2026-1',
      },
      result: {
        model: 'baseline',
        baseline: {
          strategy: 'mean_clorofila_a',
          target_variable: 'clorofila_a',
          prediction_value: 15.0,
          train_sample_count: 8,
          validation_sample_count: 2,
        },
        prediction_value: 15.0,
        predictions: [15.0, 15.0],
        metrics: {
          mae: 2.3456,
          rmse: 3.4567,
        },
        version: 'version-2026-1',
        dataset_version_id: 'version-2026-1',
        model_version_id: null,
        reproducibility: { processing_revision: 'test-build-158' },
        status: 'completed',
        provenance: {
          dataset_id: 'dataset-1',
          version_id: 'version-2026-1',
          version_number: '3',
          manifest_checksum: 'a'.repeat(64),
          origin: 'synthetic',
          sources: [
            {
              id: 'pilot-source',
              source_name: 'Synthetic pilot fixture',
              checksum: 'b'.repeat(64),
              is_synthetic: true,
              is_experimental: false,
            },
          ],
          pilot_fixture: {
            dataset_version: 'piloto-v1',
            scene_identifier: 'escena-sintetica-01',
            random_seed: 42,
          },
        },
        limitations: [
          'No se calculó exactitud (accuracy) contra valores de referencia independientes.',
        ],
        warnings: [
          'Modelo baseline de referencia basado en la media de clorofila_a de entrenamiento.',
        ],
      },
      dataset_version_id: 'version-2026-1',
      model_version_id: null,
      requested_by: 'user-1',
      error_message: null,
      created_at: '2026-11-23T12:00:00Z',
      started_at: '2026-11-23T12:00:01Z',
      completed_at: '2026-11-23T12:00:02Z',
      updated_at: null,
    });

    render(
      <MemoryRouter initialEntries={['/scientific/jobs/job-train-161']}>
        <Routes>
          <Route
            path="/scientific/jobs/:jobId"
            element={<ScientificJobDetail />}
          />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByText('2.3456')).toBeInTheDocument();
    expect(screen.getByText('3.4567')).toBeInTheDocument();
    const modelDetail = screen.getByText('Modelo evaluado').closest('.detail');
    expect(modelDetail).toHaveTextContent('baseline');
    const strategyDetail = screen
      .getByText('Estrategia baseline')
      .closest('.detail');
    expect(strategyDetail).toHaveTextContent('mean_clorofila_a');
    expect(screen.getAllByText('version-2026-1').length).toBeGreaterThanOrEqual(
      1
    );
    expect(screen.getAllByText('Completado').length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText('Modelo evaluado')).toBeInTheDocument();
    expect(screen.getByText('Revisión del procesamiento')).toBeInTheDocument();
    expect(screen.getByText('test-build-158')).toBeInTheDocument();
    expect(screen.getByText('baseline')).toBeInTheDocument();
    expect(screen.getByText('Métricas frente al baseline')).toBeInTheDocument();
    expect(
      screen.getAllByText('mean_clorofila_a').length
    ).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('clorofila_a')).toBeInTheDocument();
    expect(screen.getByText('15')).toBeInTheDocument();
    expect(screen.getByText('8')).toBeInTheDocument();
    expect(screen.getByText('2')).toBeInTheDocument();
    expect(screen.getByText('Condición experimental')).toBeInTheDocument();
    expect(
      screen.getByText('Resultado piloto preliminar.')
    ).toBeInTheDocument();
    expect(screen.getByText('Procedencia de datos')).toBeInTheDocument();
    expect(screen.getByText('Sintético')).toBeInTheDocument();
    expect(screen.getByText('3 (version-2026-1)')).toBeInTheDocument();
    expect(
      screen.getByText('Synthetic pilot fixture — sintética')
    ).toBeInTheDocument();
    expect(screen.getByText('Fixture piloto')).toBeInTheDocument();
    expect(screen.getByText('piloto-v1')).toBeInTheDocument();
    expect(screen.getByText('escena-sintetica-01')).toBeInTheDocument();
    expect(screen.getByText('42')).toBeInTheDocument();
    expect(screen.getByText('Limitaciones científicas')).toBeInTheDocument();
    expect(
      screen.getByText(
        'No se calculó exactitud (accuracy) contra valores de referencia independientes.'
      )
    ).toBeInTheDocument();
  });

  it('muestra condición experimental por defecto y tamaños disponibles en formato limpio', async () => {
    vi.mocked(executionsService.getJobStatus).mockResolvedValue({
      job_id: 'job-train-default',
      job_type: 'training',
      status: 'completed',
      config: {},
      result: {
        model: 'baseline',
        baseline: {
          strategy: 'mean_clorofila_a',
          target_variable: 'clorofila_a',
          prediction_value: 12.5,
          train_sample_count: 6,
          validation_sample_count: 3,
        },
        prediction_value: 12.5,
        predictions: [12.5],
        metrics: {
          mae: 1.25,
          rmse: 1.75,
        },
        reproducibility: { processing_revision: null },
        warnings: [],
        status: 'completed',
      },
      dataset_version_id: null,
      model_version_id: null,
      requested_by: null,
      error_message: null,
      created_at: '2026-11-23T12:00:00Z',
      started_at: null,
      completed_at: '2026-11-23T12:00:02Z',
      updated_at: null,
    });

    render(
      <MemoryRouter initialEntries={['/scientific/jobs/job-train-default']}>
        <Routes>
          <Route
            path="/scientific/jobs/:jobId"
            element={<ScientificJobDetail />}
          />
        </Routes>
      </MemoryRouter>
    );

    expect(
      await screen.findByText('Métricas frente al baseline')
    ).toBeInTheDocument();
    expect(screen.getByText('1.2500')).toBeInTheDocument();
    expect(screen.getByText('1.7500')).toBeInTheDocument();
    const processingRevisionDetail = screen
      .getByText('Revisión del procesamiento')
      .closest('.detail');
    expect(processingRevisionDetail).toHaveTextContent('No informada');
    expect(screen.getByText('6')).toBeInTheDocument();
    expect(screen.getByText('3')).toBeInTheDocument();
    expect(
      screen.getByText(
        'Modelo piloto preliminar basado en un baseline de referencia.'
      )
    ).toBeInTheDocument();
  });

  it('diferencia el modelo evaluado de la predicción del baseline', async () => {
    vi.mocked(executionsService.getJobStatus).mockResolvedValue({
      job_id: 'job-train-linear',
      job_type: 'training',
      status: 'completed',
      config: {},
      result: {
        model: 'linear_regression',
        baseline: {
          strategy: 'mean_clorofila_a',
          target_variable: 'clorofila_a',
          prediction_value: 10,
          train_sample_count: 8,
          validation_sample_count: 2,
        },
        prediction_value: 42,
        predictions: [42, 42],
        metrics: {
          mae: 1.2345,
          rmse: 2.3456,
        },
        warnings: ['   ', 'Advertencia lineal'],
        status: 'completed',
      },
      dataset_version_id: null,
      model_version_id: null,
      requested_by: null,
      error_message: null,
      created_at: '2026-11-23T12:00:00Z',
      started_at: null,
      completed_at: null,
      updated_at: null,
    });

    render(
      <MemoryRouter initialEntries={['/scientific/jobs/job-train-linear']}>
        <Routes>
          <Route
            path="/scientific/jobs/:jobId"
            element={<ScientificJobDetail />}
          />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByText('linear_regression')).toBeInTheDocument();
    expect(screen.getByText('Predicción baseline')).toBeInTheDocument();
    const baselineDetail = screen
      .getByText('Predicción baseline')
      .closest('.detail');
    expect(baselineDetail).toHaveTextContent('10');
    expect(screen.queryByText(/ {3}/)).not.toBeInTheDocument();
    expect(screen.getByText('Advertencia lineal')).toBeInTheDocument();
  });

  it('muestra fallbacks para métricas y particiones numéricamente inválidas', async () => {
    vi.mocked(executionsService.getJobStatus).mockResolvedValue({
      job_id: 'job-train-invalid',
      job_type: 'training',
      status: 'completed',
      config: {},
      result: {
        model: 'linear_regression',
        baseline: {
          strategy: 'mean_clorofila_a',
          target_variable: 'clorofila_a',
          prediction_value: 10,
          train_sample_count: Number.NaN,
          validation_sample_count: Number.POSITIVE_INFINITY,
        },
        prediction_value: 42,
        metrics: {
          mae: Number.POSITIVE_INFINITY,
          rmse: Number.NaN,
        },
        warnings: [],
        status: 'completed',
      },
      dataset_version_id: null,
      model_version_id: null,
      requested_by: null,
      error_message: null,
      created_at: '2026-11-23T12:00:00Z',
      started_at: null,
      completed_at: null,
      updated_at: null,
    });

    render(
      <MemoryRouter initialEntries={['/scientific/jobs/job-train-invalid']}>
        <Routes>
          <Route
            path="/scientific/jobs/:jobId"
            element={<ScientificJobDetail />}
          />
        </Routes>
      </MemoryRouter>
    );

    expect(
      await screen.findByText('Métricas frente al baseline')
    ).toBeInTheDocument();
    expect(screen.getAllByText('No disponible').length).toBeGreaterThanOrEqual(
      4
    );

    const trainingDetail = screen
      .getByText('Tamaño de entrenamiento')
      .closest('.detail');
    expect(trainingDetail).toHaveTextContent('No disponible');

    const evaluationDetail = screen
      .getByText('Tamaño de evaluación')
      .closest('.detail');
    expect(evaluationDetail).toHaveTextContent('No disponible');
  });

  it('muestra la trazabilidad disponible y mantiene deshabilitados los enlaces incompletos', async () => {
    vi.mocked(executionsService.getJobStatus).mockResolvedValue({
      job_id: 'job-123',
      job_type: 'estimation',
      status: 'completed',
      config: {
        model_id: 'model-1',
        scene_id: 'scene-1',
        training_job_id: 'config-training-1',
        dataset_id: 'config-dataset-1',
        dataset_version_id: ' config-version-1 ',
      },
      result: {
        training_job_id: ' ',
        dataset_id: ' ',
        dataset_version_id: ' ',
      },
      dataset_version_id: '  ',
      model_version_id: 'model-version-1',
      requested_by: 'user-1',
      error_message: null,
      created_at: '2026-11-20T12:00:00Z',
      started_at: null,
      completed_at: null,
      updated_at: null,
    });

    render(
      <MemoryRouter initialEntries={['/scientific/jobs/job-123']}>
        <Routes>
          <Route
            path="/scientific/jobs/:jobId"
            element={<ScientificJobDetail />}
          />
        </Routes>
      </MemoryRouter>
    );

    expect(
      (await screen.findAllByText('config-version-1')).length
    ).toBeGreaterThanOrEqual(1);
    expect(
      screen.getAllByText('model-version-1').length
    ).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('model-1').length).toBeGreaterThanOrEqual(1);
    expect(
      screen.getAllByText('config-dataset-1').length
    ).toBeGreaterThanOrEqual(1);
    expect(
      screen.getByRole('link', { name: 'Ver entrenamiento config-training-1' })
    ).toHaveAttribute('href', '/scientific/jobs/config-training-1');
    expect(screen.getAllByText('scene-1').length).toBeGreaterThanOrEqual(1);
    expect(
      screen.getByRole('button', { name: 'Abrir manifiesto' })
    ).toBeDisabled();
    expect(
      screen.getByRole('button', { name: 'Abrir artefacto' })
    ).toBeDisabled();
    expect(executionsService.getJobStatus).toHaveBeenCalledWith(
      'job-123',
      expect.any(AbortSignal)
    );
  });

  it('indica cuando la API no entrega referencias de dataset o artefacto', async () => {
    vi.mocked(executionsService.getJobStatus).mockResolvedValue({
      job_id: 'job-456',
      job_type: 'estimation',
      status: 'queued',
      config: {},
      result: null,
      dataset_version_id: null,
      model_version_id: null,
      requested_by: null,
      error_message: null,
      created_at: '2026-11-20T12:00:00Z',
      started_at: null,
      completed_at: null,
      updated_at: null,
    });

    render(
      <MemoryRouter initialEntries={['/scientific/jobs/job-456']}>
        <Routes>
          <Route
            path="/scientific/jobs/:jobId"
            element={<ScientificJobDetail />}
          />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findAllByText('No informada por la API')).toHaveLength(
      5
    );
    expect(
      screen.queryByRole('button', { name: 'Abrir manifiesto' })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Abrir artefacto' })
    ).not.toBeInTheDocument();
  });

  it('muestra una tabla accesible de resultados por punto con sus advertencias', async () => {
    vi.mocked(executionsService.getJobStatus).mockResolvedValue({
      job_id: 'job-est-177',
      job_type: 'estimation',
      status: 'completed',
      config: { model_id: 'model-1', scene_id: 'scene-1' },
      result: {
        model_id: 'model-1',
        artifact_checksum: 'checksum-1',
        point_count: 2,
        unit: 'ug/L',
        warnings: ['Advertencia general'],
        predictions: [
          {
            point_id: 'p1',
            station_name: 'Estación Centro',
            station_code: 'EST-01',
            latitude: -38.7359,
            longitude: -72.5904,
            predicted_value: 12.345,
            unit: 'ug/L',
            warning: 'Valor cercano al límite',
          },
          {
            point_id: 'p2',
            predicted_value: null,
            value: 8,
          },
        ],
      },
      dataset_version_id: null,
      model_version_id: 'model-version-1',
      requested_by: 'user-1',
      error_message: null,
      created_at: '2026-11-24T12:00:00Z',
      started_at: '2026-11-24T12:00:01Z',
      completed_at: '2026-11-24T12:00:02Z',
      updated_at: null,
    });

    render(
      <MemoryRouter initialEntries={['/scientific/jobs/job-est-177']}>
        <Routes>
          <Route
            path="/scientific/jobs/:jobId"
            element={<ScientificJobDetail />}
          />
        </Routes>
      </MemoryRouter>
    );

    expect(
      await screen.findByRole('heading', { name: 'Resultados por punto' })
    ).toBeInTheDocument();
    expect(screen.getByRole('table')).toBeInTheDocument();
    expect(
      screen.getByRole('columnheader', { name: 'Estación / Coordenada' })
    ).toBeInTheDocument();
    expect(screen.getByText('Estación Centro')).toBeInTheDocument();
    expect(screen.getByText('-38.7359, -72.5904')).toBeInTheDocument();
    expect(screen.getByText('12.3450')).toBeInTheDocument();
    expect(screen.getAllByText('ug/L').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('Valor cercano al límite')).toBeInTheDocument();
    expect(screen.getByText('p2')).toBeInTheDocument();
    expect(screen.getByText('8')).toBeInTheDocument();
    expect(
      screen.getAllByText('Advertencia general').length
    ).toBeGreaterThanOrEqual(1);
    expect(
      screen.getByRole('region', { name: 'Mapa de puntos de estimación' })
    ).toBeInTheDocument();
    expect(screen.getByTestId('base-map')).toBeInTheDocument();
    expect(vi.mocked(BaseMap).mock.calls[0]?.[0]).toMatchObject({
      interactive: false,
      geometries: {
        type: 'FeatureCollection',
        features: [
          {
            geometry: {
              type: 'Point',
              coordinates: [-72.5904, -38.7359],
            },
          },
        ],
      },
    });
  });

  it('enlaza el modelo, entrenamiento y dataset de origen de la estimación', async () => {
    vi.mocked(executionsService.getJobStatus).mockResolvedValue({
      job_id: 'job-estimation',
      job_type: 'estimation',
      status: 'completed',
      config: { model_id: 'model-config', scene_id: 'scene-1' },
      result: {
        model_name: 'random_forest',
        model_id: 'model-1',
        training_job_id: 'job-training-1',
        dataset_id: 'dataset-1',
        dataset_version_id: 'dataset-version-1',
        predictions: [],
      },
      dataset_version_id: null,
      model_version_id: null,
      requested_by: 'user-1',
      error_message: null,
      created_at: '2026-11-24T12:00:00Z',
      started_at: '2026-11-24T12:00:01Z',
      completed_at: '2026-11-24T12:00:02Z',
      updated_at: null,
    });

    render(
      <MemoryRouter initialEntries={['/scientific/jobs/job-estimation']}>
        <Routes>
          <Route
            path="/scientific/jobs/:jobId"
            element={<ScientificJobDetail />}
          />
        </Routes>
      </MemoryRouter>
    );

    expect(
      await screen.findByText('random_forest (model-1)')
    ).toBeInTheDocument();
    expect(
      screen.getByRole('link', { name: 'Ver entrenamiento job-training-1' })
    ).toHaveAttribute('href', '/scientific/jobs/job-training-1');
    expect(screen.getByText('dataset-1')).toBeInTheDocument();
    expect(screen.getAllByText('dataset-version-1').length).toBeGreaterThan(0);
  });

  it('no conserva el detalle anterior si falla la carga del entrenamiento enlazado', async () => {
    vi.mocked(executionsService.getJobStatus)
      .mockResolvedValueOnce({
        job_id: 'job-estimation',
        job_type: 'estimation',
        status: 'completed',
        config: {},
        result: {
          model_name: 'modelo-anterior',
          training_job_id: 'job-training-target',
        },
        dataset_version_id: null,
        model_version_id: null,
        requested_by: null,
        error_message: null,
        created_at: '2026-11-24T12:00:00Z',
        started_at: null,
        completed_at: null,
        updated_at: null,
      })
      .mockRejectedValueOnce(new Error('No se pudo cargar el entrenamiento.'));

    render(
      <MemoryRouter initialEntries={['/scientific/jobs/job-estimation']}>
        <Routes>
          <Route
            path="/scientific/jobs/:jobId"
            element={<ScientificJobDetail />}
          />
        </Routes>
      </MemoryRouter>
    );

    fireEvent.click(
      await screen.findByRole('link', {
        name: 'Ver entrenamiento job-training-target',
      })
    );

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'No se pudo cargar el entrenamiento.'
    );
    expect(screen.queryByText('modelo-anterior')).not.toBeInTheDocument();
  });

  it('mantiene la tabla y avisa si los puntos no tienen coordenadas válidas', async () => {
    vi.mocked(executionsService.getJobStatus).mockResolvedValue({
      job_id: 'job-est-178',
      job_type: 'estimation',
      status: 'completed',
      config: { model_id: 'model-1', scene_id: 'scene-1' },
      result: {
        predictions: [
          {
            point_id: 'punto-sin-coordenadas',
            latitude: null,
            longitude: null,
          },
        ],
      },
      dataset_version_id: null,
      model_version_id: null,
      requested_by: null,
      error_message: null,
      created_at: '2026-11-24T12:00:00Z',
      started_at: null,
      completed_at: null,
      updated_at: null,
    });

    render(
      <MemoryRouter initialEntries={['/scientific/jobs/job-est-178']}>
        <Routes>
          <Route
            path="/scientific/jobs/:jobId"
            element={<ScientificJobDetail />}
          />
        </Routes>
      </MemoryRouter>
    );

    expect(
      await screen.findByRole('heading', { name: 'Resultados por punto' })
    ).toBeInTheDocument();
    expect(screen.getByText('punto-sin-coordenadas')).toBeInTheDocument();
    expect(
      screen.getByText('No hay coordenadas válidas para mostrar en el mapa.')
    ).toBeInTheDocument();
    expect(screen.getByRole('table')).toBeInTheDocument();
    expect(
      screen.queryByRole('region', { name: 'Mapa de puntos de estimación' })
    ).not.toBeInTheDocument();
    expect(BaseMap).not.toHaveBeenCalled();
  });

  it('muestra el resumen de la estimación con valor, unidad, incertidumbre y RN-10', async () => {
    vi.mocked(executionsService.getJobStatus).mockResolvedValue({
      job_id: 'job-est-summary',
      job_type: 'estimation',
      status: 'completed',
      config: { model_id: 'model-ndci', scene_id: 'scene-s2' },
      result: {
        estimated_value: 7.89,
        unit: 'ug/L',
        model: 'NDCI',
        acquisition_date: '2026-11-20T00:00:00Z',
        uncertainty: {
          lower: 6.5,
          upper: 9.2,
          calibrated: true,
          unit: 'ug/L',
        },
        usage_limits: ['No usar como alerta sanitaria.'],
        warnings: ['Escena con nubosidad parcial.'],
      },
      dataset_version_id: null,
      model_version_id: 'model-version-ndci',
      scene_id: 'scene-s2',
      requested_by: 'user-1',
      error_message: null,
      created_at: '2026-11-25T12:00:00Z',
      started_at: '2026-11-25T12:00:01Z',
      completed_at: '2026-11-25T12:00:02Z',
      updated_at: null,
    });

    render(
      <MemoryRouter initialEntries={['/estimations/job-est-summary']}>
        <Routes>
          <Route
            path="/estimations/:jobId"
            element={<ScientificJobDetail />}
          />
        </Routes>
      </MemoryRouter>
    );

    expect(
      await screen.findByRole('heading', { name: 'Resumen de la estimación' })
    ).toBeInTheDocument();
    expect(screen.getByText('7.89 ug/L')).toBeInTheDocument();
    expect(screen.getByText('ug/L')).toBeInTheDocument();
    const dateDetail = screen
      .getByText('Fecha de estimación')
      .closest('.detail');
    expect(dateDetail).not.toBeNull();
    expect(dateDetail).not.toHaveTextContent('No disponible');
    expect(
      screen.getByText('Estado').closest('.detail')
    ).toHaveTextContent('Completado');
    expect(
      screen.getByText('Intervalo 6.5 – 9.2 ug/L (calibrada)')
    ).toBeInTheDocument();
    expect(screen.getByText('NDCI')).toBeInTheDocument();
    expect(
      screen.getAllByText('model-version-ndci').length
    ).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('scene-s2').length).toBeGreaterThanOrEqual(1);
    expect(
      screen.getByText('Escena con nubosidad parcial.')
    ).toBeInTheDocument();
    expect(
      screen.getByText('No usar como alerta sanitaria.')
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        'La clorofila-a es un indicador de biomasa fitoplanctónica y no confirma toxicidad ni constituye una alerta sanitaria.'
      )
    ).toBeInTheDocument();
    expect(executionsService.getJobStatus).toHaveBeenCalledWith(
      'job-est-summary',
      expect.any(AbortSignal)
    );
  });

  it('no inventa un valor global ni una unidad en estimaciones multipunto', async () => {
    vi.mocked(executionsService.getJobStatus).mockResolvedValue({
      job_id: 'job-est-multipoint',
      job_type: 'estimation',
      status: 'completed',
      config: {},
      result: {
        model_name: 'random_forest',
        scene_identifier: 'escena-sintetica-42',
        points: [
          { point_id: 'p1', predicted_value: 4.2 },
          { point_id: 'p2', predicted_value: 5.7 },
        ],
      },
      dataset_version_id: null,
      model_version_id: null,
      requested_by: null,
      error_message: null,
      created_at: '2026-11-25T12:00:00Z',
      started_at: null,
      completed_at: '2026-11-25T12:00:02Z',
      updated_at: null,
    });

    render(
      <MemoryRouter initialEntries={['/estimations/job-est-multipoint']}>
        <Routes>
          <Route
            path="/estimations/:jobId"
            element={<ScientificJobDetail />}
          />
        </Routes>
      </MemoryRouter>
    );

    expect(
      await screen.findByRole('heading', { name: 'Resumen de la estimación' })
    ).toBeInTheDocument();
    expect(screen.getByText('Valor estimado').closest('.detail')).toHaveTextContent(
      'No disponible'
    );
    expect(
      screen.getByText('Unidad', { selector: 'span' }).closest('.detail')
    ).toHaveTextContent('No informada por la API');
    expect(
      screen.getByText('Identificador de escena').closest('.detail')
    ).toHaveTextContent('escena-sintetica-42');
    expect(
      screen.getByText('Límites de uso').closest('.detail')
    ).toHaveTextContent('No informados por la API');
    expect(
      screen.getAllByText('random_forest').length
    ).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('4.2000').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('5.7000').length).toBeGreaterThanOrEqual(1);
    expect(
      screen.getAllByText('No informada por la API').length
    ).toBeGreaterThanOrEqual(1);
  });

  it('muestra un error amigable y la correlación cuando falla la consulta', async () => {
    vi.mocked(executionsService.getJobStatus).mockRejectedValueOnce(
      new ApiError({
        message: 'Not found',
        status: 404,
        correlationId: 'corr-est-404',
      })
    );

    render(
      <MemoryRouter initialEntries={['/estimations/job-missing']}>
        <Routes>
          <Route
            path="/estimations/:jobId"
            element={<ScientificJobDetail />}
          />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'No se encontró la estimación solicitada o no pertenece a tu organización.'
    );
    expect(screen.getByRole('alert')).toHaveTextContent('Referencia de correlación: corr-est-404');
  });

  it.each([
    {
      status: 401,
      message: 'Unauthorized',
      expected:
        'Tu sesión expiró o no es válida. Inicia sesión nuevamente.',
      correlationId: 'corr-est-401',
    },
    {
      status: 403,
      message: 'Forbidden',
      expected: 'No tienes permisos para consultar esta estimación.',
      correlationId: 'corr-est-403',
    },
    {
      status: 503,
      message: 'Service unavailable',
      expected:
        'El servicio de estimaciones no está disponible. Intenta nuevamente en unos segundos.',
      correlationId: 'corr-est-503',
    },
  ])(
    'traduce el error $status a un mensaje accionable con correlación',
    async ({ status, message, expected, correlationId }) => {
      vi.mocked(executionsService.getJobStatus).mockRejectedValueOnce(
        new ApiError({ message, status, correlationId })
      );

      render(
        <MemoryRouter initialEntries={['/estimations/job-error-status']}>
          <Routes>
            <Route
              path="/estimations/:jobId"
              element={<ScientificJobDetail />}
            />
          </Routes>
        </MemoryRouter>
      );

      expect(await screen.findByRole('alert')).toHaveTextContent(expected);
      expect(screen.getByRole('alert')).toHaveTextContent(`Referencia de correlación: ${correlationId}`);
    }
  );

  it('distingue un 422 por falta de X-Organization-ID de una validación del identificador', async () => {
    vi.mocked(executionsService.getJobStatus).mockRejectedValueOnce(
      new ApiError({
        message: 'Unprocessable Entity',
        status: 422,
        details: {
          detail: [
            {
              loc: ['header', 'X-Organization-ID'],
              msg: 'Field required',
            },
          ],
        },
      })
    );

    const { unmount } = render(
      <MemoryRouter initialEntries={['/estimations/job-missing-org']}>
        <Routes>
          <Route
            path="/estimations/:jobId"
            element={<ScientificJobDetail />}
          />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'No se pudo identificar tu organización. Inicia sesión nuevamente o selecciona una organización activa.'
    );
    unmount();

    vi.mocked(executionsService.getJobStatus).mockRejectedValueOnce(
      new ApiError({
        message: 'Unprocessable Entity',
        status: 422,
        details: { detail: [{ loc: ['path', 'job_id'], msg: 'Invalid UUID' }] },
      })
    );

    render(
      <MemoryRouter initialEntries={['/estimations/job-invalid-id']}>
        <Routes>
          <Route
            path="/estimations/:jobId"
            element={<ScientificJobDetail />}
          />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'El identificador de la estimación no es válido.'
    );
  });

  it('muestra un mensaje de red cuando la API no está disponible', async () => {
    vi.mocked(executionsService.getJobStatus).mockRejectedValueOnce(
      new ApiError({
        message: 'Error de red o servidor no disponible',
        status: 0,
        isNetworkError: true,
        correlationId: 'corr-est-network',
      })
    );

    render(
      <MemoryRouter initialEntries={['/estimations/job-network']}>
        <Routes>
          <Route
            path="/estimations/:jobId"
            element={<ScientificJobDetail />}
          />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'No se pudo conectar con la API. Revisa tu conexión e inténtalo nuevamente.'
    );
    expect(screen.getByRole('alert')).toHaveTextContent('Referencia de correlación: corr-est-network');
  });

  it('muestra errores de carga y el mensaje de error del trabajo fallido', async () => {
    vi.mocked(executionsService.getJobStatus).mockRejectedValueOnce(
      new Error('No se pudo consultar el trabajo.')
    );

    const { unmount } = render(
      <MemoryRouter initialEntries={['/scientific/jobs/job-error']}>
        <Routes>
          <Route
            path="/scientific/jobs/:jobId"
            element={<ScientificJobDetail />}
          />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'No se pudo consultar el trabajo.'
    );
    unmount();

    vi.mocked(executionsService.getJobStatus).mockResolvedValueOnce({
      job_id: 'job-failed',
      job_type: 'estimation',
      status: 'failed',
      config: null,
      result: null,
      dataset_version_id: null,
      model_version_id: null,
      requested_by: null,
      error_message: 'Falló el procesamiento de la escena.',
      created_at: '2026-11-20T12:00:00Z',
      started_at: null,
      completed_at: null,
      updated_at: null,
    });

    render(
      <MemoryRouter initialEntries={['/scientific/jobs/job-failed']}>
        <Routes>
          <Route
            path="/scientific/jobs/:jobId"
            element={<ScientificJobDetail />}
          />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Falló el procesamiento de la escena.'
    );
    expect(screen.getAllByText('Fallido').length).toBeGreaterThanOrEqual(1);
  });

  it('reintenta un fallo temporal conservando el trabajo consultado', async () => {
    const queuedJob = {
      job_id: 'job-retry-preserve',
      job_type: 'training' as const,
      status: 'queued' as const,
      config: {},
      result: null,
      dataset_version_id: null,
      model_version_id: null,
      requested_by: null,
      error_message: null,
      created_at: '2026-11-22T12:00:00Z',
      started_at: null,
      completed_at: null,
      updated_at: null,
    };

    vi.mocked(executionsService.getJobStatus)
      .mockResolvedValueOnce(queuedJob)
      .mockRejectedValueOnce(
        new ApiError({
          message: 'Servicio no disponible',
          status: 503,
          code: 'SERVICE_UNAVAILABLE',
          correlationId: 'corr-503',
        })
      )
      .mockResolvedValueOnce({
        ...queuedJob,
        status: 'completed',
        completed_at: '2026-11-22T12:00:02Z',
        result: {
          model: 'baseline',
          prediction_value: 15.0,
          predictions: [15.0],
          metrics: { mae: 1.5, rmse: 2.5 },
        },
      });

    render(
      <MemoryRouter initialEntries={['/scientific/jobs/job-retry-preserve']}>
        <Routes>
          <Route
            path="/scientific/jobs/:jobId"
            element={<ScientificJobDetail pollIntervalMs={1} />}
          />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByText('En cola')).toBeInTheDocument();
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'El servicio de trabajos científicos no está disponible. Intenta nuevamente en unos segundos.'
    );
    expect(screen.getByText('corr-503')).toBeInTheDocument();
    expect(screen.getByText('En cola')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Reintentar' }));

    expect(
      await screen.findByText('Métricas frente al baseline')
    ).toBeInTheDocument();
    expect(executionsService.getJobStatus).toHaveBeenCalledTimes(3);
    expect(vi.mocked(executionsService.getJobStatus).mock.calls[2]?.[0]).toBe(
      'job-retry-preserve'
    );
  });

  it('deshabilita el botón de reintento mientras la consulta está en curso', async () => {
    vi.mocked(executionsService.getJobStatus)
      .mockRejectedValueOnce(
        new ApiError({
          message: 'Servicio no disponible',
          status: 503,
          code: 'SERVICE_UNAVAILABLE',
          correlationId: 'corr-503',
        })
      )
      .mockImplementationOnce(() => new Promise<never>(() => {}));

    render(
      <MemoryRouter initialEntries={['/scientific/jobs/job-retry-busy']}>
        <Routes>
          <Route
            path="/scientific/jobs/:jobId"
            element={<ScientificJobDetail />}
          />
        </Routes>
      </MemoryRouter>
    );

    fireEvent.click(
      await screen.findByRole('button', { name: 'Reintentar' })
    );

    const busyButton = await screen.findByRole('button', {
      name: 'Reintentando...',
    });
    expect(busyButton).toBeDisabled();
    fireEvent.click(busyButton);
    expect(executionsService.getJobStatus).toHaveBeenCalledTimes(2);
  });

  it('ofrece reintento ante un error de red con referencia de correlación', async () => {
    vi.mocked(executionsService.getJobStatus).mockRejectedValueOnce(
      new ApiError({
        message: 'Error de red o servidor no disponible',
        status: 0,
        code: 'NETWORK_ERROR',
        correlationId: 'corr-network',
        isNetworkError: true,
      })
    );

    render(
      <MemoryRouter initialEntries={['/scientific/jobs/job-network-error']}>
        <Routes>
          <Route
            path="/scientific/jobs/:jobId"
            element={<ScientificJobDetail />}
          />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'No se pudo conectar con la API. Revisa tu conexión e inténtalo nuevamente.'
    );
    expect(
      screen.getByRole('button', { name: 'Reintentar' })
    ).toBeInTheDocument();
    expect(screen.getByText('corr-network')).toBeInTheDocument();
  });

  it('no ofrece reintento para errores no reintentables y muestra la correlación', async () => {
    vi.mocked(executionsService.getJobStatus).mockRejectedValueOnce(
      new ApiError({
        message: 'Datos de consulta inválidos',
        status: 422,
        code: 'VALIDATION_ERROR',
        correlationId: 'corr-422',
      })
    );

    render(
      <MemoryRouter initialEntries={['/scientific/jobs/job-validation-error']}>
        <Routes>
          <Route
            path="/scientific/jobs/:jobId"
            element={<ScientificJobDetail />}
          />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'El identificador del trabajo no es válido.'
    );
    expect(screen.getByText('corr-422')).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Reintentar' })
    ).not.toBeInTheDocument();
  });

  it('muestra fallos durante el sondeo sin ocultar el último estado recibido', async () => {
    vi.mocked(executionsService.getJobStatus)
      .mockResolvedValueOnce({
        job_id: 'job-poll-error',
        job_type: 'training',
        status: 'queued',
        config: {},
        result: null,
        dataset_version_id: null,
        model_version_id: null,
        requested_by: null,
        error_message: null,
        created_at: '2026-11-22T12:00:00Z',
        started_at: null,
        completed_at: null,
        updated_at: null,
      })
      .mockRejectedValueOnce(new Error('No se pudo actualizar el estado.'));

    render(
      <MemoryRouter initialEntries={['/scientific/jobs/job-poll-error']}>
        <Routes>
          <Route
            path="/scientific/jobs/:jobId"
            element={<ScientificJobDetail pollIntervalMs={1} />}
          />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'No se pudo actualizar el estado.'
    );
    expect(screen.getByText('En cola')).toBeInTheDocument();
    expect(executionsService.getJobStatus).toHaveBeenCalledTimes(2);
  });

  it('consulta periódicamente el estado del worker hasta mostrar el resultado persistido', async () => {
    vi.mocked(executionsService.getJobStatus)
      .mockResolvedValueOnce({
        job_id: 'job-staging-1',
        job_type: 'training',
        status: 'queued',
        config: { dataset_id: 'ds-1', version_id: 'ver-1' },
        result: null,
        dataset_version_id: null,
        model_version_id: null,
        requested_by: 'user-1',
        error_message: null,
        created_at: '2026-11-22T12:00:00Z',
        started_at: null,
        completed_at: null,
        updated_at: null,
      })
      .mockResolvedValueOnce({
        job_id: 'job-staging-1',
        job_type: 'training',
        status: 'running',
        config: { dataset_id: 'ds-1', version_id: 'ver-1' },
        result: null,
        dataset_version_id: null,
        model_version_id: null,
        requested_by: 'user-1',
        error_message: null,
        created_at: '2026-11-22T12:00:00Z',
        started_at: '2026-11-22T12:00:01Z',
        completed_at: null,
        updated_at: null,
      })
      .mockResolvedValueOnce({
        job_id: 'job-staging-1',
        job_type: 'training',
        status: 'completed',
        config: { dataset_id: 'ds-1', version_id: 'ver-1' },
        result: {
          prediction_value: 15.0,
          predictions: [15.0],
          metrics: { mae: 15.0, rmse: 15.0 },
        },
        dataset_version_id: null,
        model_version_id: null,
        requested_by: 'user-1',
        error_message: null,
        created_at: '2026-11-22T12:00:00Z',
        started_at: '2026-11-22T12:00:01Z',
        completed_at: '2026-11-22T12:00:02Z',
        updated_at: '2026-11-22T12:00:02Z',
      });

    render(
      <MemoryRouter initialEntries={['/scientific/jobs/job-staging-1']}>
        <Routes>
          <Route
            path="/scientific/jobs/:jobId"
            element={<ScientificJobDetail pollIntervalMs={10} />}
          />
        </Routes>
      </MemoryRouter>
    );

    expect(
      await screen.findByText('Métricas frente al baseline')
    ).toBeInTheDocument();
    expect(screen.getByText('Modelo evaluado')).toBeInTheDocument();
    expect(screen.getByText('baseline')).toBeInTheDocument();
    expect(screen.getAllByText('Completado').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('MAE')).toBeInTheDocument();
    expect(screen.getByText('RMSE')).toBeInTheDocument();
    expect(screen.getByText('Predicción baseline')).toBeInTheDocument();
    expect(screen.getAllByText('15').length).toBeGreaterThanOrEqual(3);
    expect(screen.getAllByText('ver-1').length).toBeGreaterThanOrEqual(1);
    expect(executionsService.getJobStatus).toHaveBeenCalledTimes(3);
  });

  it('detiene el sondeo después del límite y conserva el último estado conocido', async () => {
    vi.useFakeTimers();
    vi.mocked(executionsService.getJobStatus).mockResolvedValue({
      job_id: 'job-still-running',
      job_type: 'training',
      status: 'running',
      config: {},
      result: null,
      dataset_version_id: null,
      model_version_id: null,
      requested_by: null,
      error_message: null,
      created_at: '2026-11-22T12:00:00Z',
      started_at: '2026-11-22T12:00:01Z',
      completed_at: null,
      updated_at: null,
    });

    render(
      <MemoryRouter initialEntries={['/scientific/jobs/job-still-running']}>
        <Routes>
          <Route
            path="/scientific/jobs/:jobId"
            element={<ScientificJobDetail />}
          />
        </Routes>
      </MemoryRouter>
    );

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1500 * 39);
    });

    expect(executionsService.getJobStatus).toHaveBeenCalledTimes(40);
    expect(screen.getByRole('alert')).toHaveTextContent(
      'El sondeo automático se detuvo después de 40 consultas.'
    );
    expect(screen.getByText('En ejecución')).toBeInTheDocument();
  });

  it('cancela la consulta activa al salir de la vista', () => {
    let requestSignal: AbortSignal | undefined;
    vi.mocked(executionsService.getJobStatus).mockImplementation(
      (_jobId, signal) => {
        requestSignal = signal;
        return new Promise(() => {});
      }
    );

    const { unmount } = render(
      <MemoryRouter initialEntries={['/scientific/jobs/job-cancelled']}>
        <Routes>
          <Route
            path="/scientific/jobs/:jobId"
            element={<ScientificJobDetail />}
          />
        </Routes>
      </MemoryRouter>
    );

    expect(requestSignal).toBeInstanceOf(AbortSignal);
    unmount();
    expect(requestSignal?.aborted).toBe(true);
  });

  it('ofrece descarga Markdown cuando hay informe piloto y la omite si no existe', async () => {
    const createObjectUrlSpy = vi.fn(() => 'blob:http://localhost/pilot-report');
    const revokeObjectUrlSpy = vi.fn();
    const clickSpy = vi.fn();
    Object.defineProperty(URL, 'createObjectURL', {
      value: createObjectUrlSpy,
      configurable: true,
    });
    Object.defineProperty(URL, 'revokeObjectURL', {
      value: revokeObjectUrlSpy,
      configurable: true,
    });
    const originalCreateElement = document.createElement.bind(document);
    const createElementSpy = vi
      .spyOn(document, 'createElement')
      .mockImplementation(((tagName: string) => {
        const el = originalCreateElement(tagName);
        if (tagName.toLowerCase() === 'a') {
          el.click = clickSpy;
        }
        return el;
      }) as typeof document.createElement);

    vi.mocked(executionsService.getJobStatus).mockResolvedValueOnce({
      job_id: 'job-with-report',
      job_type: 'training',
      status: 'completed',
      config: {},
      result: {
        model: 'baseline',
        prediction_value: 11.5,
        predictions: [11.5],
        metrics: { mae: 1.0, rmse: 1.5 },
        pilot_report: {
          method: {
            model: 'baseline',
            strategy: 'mean_clorofila_a',
            target_variable: 'clorofila_a',
            split_strategy: 'sequential',
            split_ratio: 0.8,
            configuration: {},
            code_version: 'v1',
            environment: 'test',
          },
          results: {
            prediction_value: 11.5,
            predictions: [11.5],
            unit: 'ug/L',
            metrics: { mae: 1.0, rmse: 1.5 },
            train_sample_count: 8,
            validation_sample_count: 2,
          },
          limitations: ['Limitación de prueba.'],
          provenance: {
            dataset_id: 'ds-1',
            dataset_version_id: 'ver-1',
            model_version_id: null,
            manifest: {
              manifest_checksum: 'c'.repeat(64),
              storage_path: null,
              sources: ['fixture-1'],
            },
          },
        },
      },
      dataset_version_id: 'ver-1',
      model_version_id: null,
      requested_by: null,
      error_message: null,
      created_at: '2026-11-29T00:00:00Z',
      started_at: null,
      completed_at: null,
      updated_at: null,
    });

    const { unmount } = render(
      <MemoryRouter initialEntries={['/scientific/jobs/job-with-report']}>
        <Routes>
          <Route
            path="/scientific/jobs/:jobId"
            element={<ScientificJobDetail />}
          />
        </Routes>
      </MemoryRouter>
    );

    const downloadBtn = await screen.findByRole('button', {
      name: 'Descargar informe (.md)',
    });
    fireEvent.click(downloadBtn);
    expect(createObjectUrlSpy).toHaveBeenCalledTimes(1);
    expect(clickSpy).toHaveBeenCalledTimes(1);
    expect(revokeObjectUrlSpy).toHaveBeenCalledTimes(1);

    createElementSpy.mockRestore();
    unmount();

    vi.mocked(executionsService.getJobStatus).mockResolvedValueOnce({
      job_id: 'job-without-report',
      job_type: 'training',
      status: 'completed',
      config: {},
      result: {
        model: 'baseline',
        prediction_value: 9,
        predictions: [9],
        metrics: { mae: 0.5, rmse: 0.5 },
      },
      dataset_version_id: null,
      model_version_id: null,
      requested_by: null,
      error_message: null,
      created_at: '2026-11-29T00:00:00Z',
      started_at: null,
      completed_at: null,
      updated_at: null,
    });

    render(
      <MemoryRouter initialEntries={['/scientific/jobs/job-without-report']}>
        <Routes>
          <Route
            path="/scientific/jobs/:jobId"
            element={<ScientificJobDetail />}
          />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByText('Métricas frente al baseline')).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Descargar informe (.md)' })
    ).not.toBeInTheDocument();
  });
  it('mantiene el token de reintento monotónico al reintentar tras navegar a otro trabajo', async () => {
    vi.mocked(executionsService.getJobStatus)
      .mockResolvedValueOnce(queuedJob('job-retry-a'))
      .mockRejectedValueOnce(temporaryFailure('corr-a'))
      .mockResolvedValueOnce(completedJob('job-retry-a'))
      .mockResolvedValueOnce(queuedJob('job-retry-b'))
      .mockRejectedValueOnce(temporaryFailure('corr-b'))
      .mockImplementationOnce(pending);

    render(
      <MemoryRouter initialEntries={['/scientific/jobs/job-retry-a']}>
        <NavigateTo to="/scientific/jobs/job-retry-b" />
        <Routes>
          <Route
            path="/scientific/jobs/:jobId"
            element={<ScientificJobDetail pollIntervalMs={1} />}
          />
        </Routes>
      </MemoryRouter>
    );

    // job-A: fallo temporal durante el sondeo -> reintento (token 1) exitoso.
    expect(await screen.findByText('corr-a')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Reintentar' }));
    expect(await screen.findByText('Métricas frente al baseline')).toBeInTheDocument();

    // Misma instancia de la vista, otro jobId.
    fireEvent.click(screen.getByRole('button', { name: 'Ir a /scientific/jobs/job-retry-b' }));
    expect(await screen.findByText('corr-b')).toBeInTheDocument();
    expect(screen.getByText('job-retry-b', { selector: '.code-pill' })).toBeInTheDocument();

    // job-B: el reintento usa el token 2; con un token reiniciado (1 > 1) se
    // trataría como carga inicial y vaciaría la ficha.
    fireEvent.click(screen.getByRole('button', { name: 'Reintentar' }));
    expectRetryKeepsJobVisible('job-retry-b');
    expect(screen.queryByText('job-retry-a', { selector: '.code-pill' })).not.toBeInTheDocument();
    expect(vi.mocked(executionsService.getJobStatus).mock.calls.map((call) => call[0])).toEqual([
      'job-retry-a',
      'job-retry-a',
      'job-retry-a',
      'job-retry-b',
      'job-retry-b',
      'job-retry-b',
    ]);
  });

  it('sigue tratando como reintento manual un efecto re-ejecutado antes de completar la consulta', async () => {
    vi.mocked(executionsService.getJobStatus)
      .mockResolvedValueOnce(queuedJob('job-retry-rerun'))
      .mockRejectedValueOnce(temporaryFailure('corr-rerun'))
      .mockImplementationOnce(pending)
      .mockImplementationOnce(pending);

    const renderView = (pollIntervalMs: number) => (
      <MemoryRouter initialEntries={['/scientific/jobs/job-retry-rerun']}>
        <Routes>
          <Route
            path="/scientific/jobs/:jobId"
            element={<ScientificJobDetail pollIntervalMs={pollIntervalMs} />}
          />
        </Routes>
      </MemoryRouter>
    );
    const { rerender } = render(renderView(1));

    expect(await screen.findByText('corr-rerun')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Reintentar' }));
    expectRetryKeepsJobVisible('job-retry-rerun');

    // El efecto se limpia y se vuelve a montar con el mismo reintento pendiente
    // (lo que hace StrictMode en desarrollo): la primera ejecución abortada no
    // debe marcar el token como atendido.
    rerender(renderView(2));
    expectRetryKeepsJobVisible('job-retry-rerun');
    expect(executionsService.getJobStatus).toHaveBeenCalledTimes(4);
  });

  it('reintenta bajo React.StrictMode conservando el trabajo y recuperando el resultado', async () => {
    vi.mocked(executionsService.getJobStatus).mockImplementation(async () =>
      queuedJob('job-retry-strict')
    );

    render(
      <StrictMode>
        <MemoryRouter initialEntries={['/scientific/jobs/job-retry-strict']}>
          <Routes>
            <Route
              path="/scientific/jobs/:jobId"
              element={<ScientificJobDetail pollIntervalMs={1} />}
            />
          </Routes>
        </MemoryRouter>
      </StrictMode>
    );

    expect(await screen.findByText('En cola')).toBeInTheDocument();
    vi.mocked(executionsService.getJobStatus).mockRejectedValueOnce(
      temporaryFailure('corr-strict')
    );
    expect(await screen.findByText('corr-strict')).toBeInTheDocument();

    vi.mocked(executionsService.getJobStatus).mockImplementation(async () =>
      completedJob('job-retry-strict')
    );
    fireEvent.click(screen.getByRole('button', { name: 'Reintentar' }));

    expect(await screen.findByText('Métricas frente al baseline')).toBeInTheDocument();
    expect(screen.getByText('job-retry-strict', { selector: '.code-pill' })).toBeInTheDocument();
    expect(screen.queryByText('Cargando detalle del trabajo...')).not.toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });
});
