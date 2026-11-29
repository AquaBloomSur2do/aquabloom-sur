import { useEffect, useMemo, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import type { FeatureCollection, Geometry } from 'geojson';
import BaseMap from '../components/Map/BaseMap';
import { executionsService } from '../services/executions';
import {
  buildPilotReportFilename,
  buildPilotReportMarkdown,
} from '../services/pilotReportMarkdown';
import type {
  JobStatusResponse,
  PointPredictionItem,
  TrainingJobResult,
} from '../services/executions';

const DEFAULT_POLL_INTERVAL_MS = 1500;
const MAX_POLL_ATTEMPTS = 40;

const statusPresentation: Record<
  JobStatusResponse['status'],
  { className: string; label: string; icon: string }
> = {
  completed: { className: 'badge validated', label: 'Completado', icon: '✓' },
  failed: { className: 'badge reported', label: 'Fallido', icon: '!' },
  running: { className: 'badge restricted', label: 'En ejecución', icon: '↻' },
  queued: { className: 'badge draft', label: 'En cola', icon: '•' },
};

interface ScientificJobDetailProps {
  pollIntervalMs?: number;
}

function isInProgressStatus(status: JobStatusResponse['status']): boolean {
  return status === 'queued' || status === 'running';
}

function resolveDatasetVersionId(job: JobStatusResponse): string | null {
  const candidates = [
    job.result?.dataset_version_id,
    job.dataset_version_id,
    job.config?.dataset_version_id,
    job.config?.version_id,
  ];
  return (
    candidates.find(
      (candidate): candidate is string =>
        typeof candidate === 'string' && candidate.trim().length > 0
    )?.trim() ?? null
  );
}

function resolveEvidenceId(value: unknown, fallback: unknown): string | null {
  const candidates = [value, fallback];
  return (
    candidates.find(
      (candidate): candidate is string =>
        typeof candidate === 'string' && candidate.trim().length > 0
    )?.trim() ?? null
  );
}

const STRUCTURED_RESULT_KEYS = new Set([
  'model',
  'baseline',
  'prediction_value',
  'predictions',
  'metrics',
  'version',
  'dataset_version_id',
  'model_version_id',
  'status',
  'warnings',
  'unit',
  'point_count',
  'model_id',
  'model_name',
  'training_job_id',
  'dataset_id',
  'model_artifact',
  'artifact_checksum',
  'provenance',
  'limitations',
  'reproducibility',
  'pilot_report',
]);

const datasetOriginLabels = {
  synthetic: 'Sintético',
  real: 'No marcado como sintético por el manifiesto',
  mixed: 'Mixto (sintético y no sintético)',
  unknown: 'Desconocido',
};

function displayValue(value: unknown): string {
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') {
    return String(value);
  }
  return JSON.stringify(value) ?? String(value);
}

function formatMetric(value: number | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) {
    return 'No disponible';
  }
  return Number.isInteger(value) ? String(value) : value.toFixed(4);
}

function formatSampleCount(value: number | undefined): string {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0
    ? String(value)
    : 'No disponible';
}

function normalizeWarnings(warnings: string[] | undefined): string[] {
  if (!Array.isArray(warnings)) {
    return [];
  }
  return warnings
    .map((warning) => warning.trim())
    .filter((warning) => warning.length > 0);
}

function normalizeLimitations(
  limitations: string[] | undefined
): string[] {
  if (!Array.isArray(limitations)) {
    return [];
  }
  return limitations
    .map((limitation) => limitation.trim())
    .filter((limitation) => limitation.length > 0);
}

function formatPointValue(value: number | null | undefined): string {
  if (typeof value !== 'number' || Number.isNaN(value)) {
    return 'No disponible';
  }
  return Number.isInteger(value) ? String(value) : value.toFixed(4);
}

function isPointPredictionList(
  predictions: number[] | PointPredictionItem[] | undefined
): predictions is PointPredictionItem[] {
  return (
    Array.isArray(predictions) &&
    predictions.some(
      (prediction) => typeof prediction === 'object' && prediction !== null
    )
  );
}

function isStructuredTrainingResult(result: TrainingJobResult): boolean {
  if (isPointPredictionList(result.predictions)) {
    return false;
  }
  const normalizedWarnings = normalizeWarnings(result.warnings);
  return Boolean(
    result.metrics ||
      result.model ||
      result.baseline ||
      result.version ||
      result.model_version_id ||
      result.dataset_version_id ||
      result.provenance ||
      result.limitations?.length ||
      normalizedWarnings.length > 0
  );
}

function formatCoordinates(
  latitude: number | null | undefined,
  longitude: number | null | undefined
): string | null {
  if (
    typeof latitude !== 'number' ||
    !Number.isFinite(latitude) ||
    typeof longitude !== 'number' ||
    !Number.isFinite(longitude)
  ) {
    return null;
  }
  return `${latitude}, ${longitude}`;
}

function hasValidCoordinates(
  prediction: PointPredictionItem
): prediction is PointPredictionItem & {
  latitude: number;
  longitude: number;
} {
  return (
    typeof prediction.latitude === 'number' &&
    Number.isFinite(prediction.latitude) &&
    prediction.latitude >= -90 &&
    prediction.latitude <= 90 &&
    typeof prediction.longitude === 'number' &&
    Number.isFinite(prediction.longitude) &&
    prediction.longitude >= -180 &&
    prediction.longitude <= 180
  );
}

function getExperimentalCondition(result: TrainingJobResult): string {
  const normalizedWarnings = normalizeWarnings(result.warnings);
  if (normalizedWarnings.length > 0) {
    return 'Resultado piloto preliminar.';
  }
  return result.model === 'baseline'
    ? 'Modelo piloto preliminar basado en un baseline de referencia.'
    : 'Resultado piloto preliminar.';
}

interface PilotReportData {
  method?: {
    model?: string;
    strategy?: string;
    target_variable?: string;
    code_version?: string;
    environment?: string;
  };
  results?: {
    prediction_value?: number;
    metrics?: {
      mae?: number;
      rmse?: number;
    };
  };
  limitations?: string[];
  provenance?: {
    dataset_id?: string | null;
    dataset_version_id?: string;
    model_version_id?: string | null;
    manifest?: {
      manifest_checksum?: string;
    };
  };
}

function parsePilotReport(raw: unknown): PilotReportData | null {
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
    return null;
  }
  return raw as PilotReportData;
}

function getScientificWarningsList(
  result: TrainingJobResult
): Array<{ label: string; text: string }> {
  const hasSyntheticSource =
    result.provenance?.origin === 'synthetic' ||
    (Array.isArray(result.provenance?.sources) &&
      result.provenance.sources.some((source) => source.is_synthetic));
  const hasMixedSource = result.provenance?.origin === 'mixed';

  const experimentalText = hasMixedSource
    ? 'Valores experimentales obtenidos con datos mixtos (sintéticos y observacionales preliminares).'
    : hasSyntheticSource
      ? 'Valores experimentales generados con datos sintéticos de demostración; no corresponden a mediciones de terreno validadas.'
      : 'Valores experimentales de carácter preliminar; requieren validación antes de su uso operativo.';

  return [
    {
      label: 'Carácter experimental',
      text: experimentalText,
    },
    {
      label: 'Ausencia de incertidumbre',
      text: 'Este resultado no incluye incertidumbre calibrada ni intervalos de confianza.',
    },
    {
      label: 'Límites de interpretación de clorofila-a',
      text: 'La clorofila-a es un indicador de biomasa algal y no confirma toxicidad del agua ni reemplaza análisis sanitarios.',
    },
  ];
}

export function ScientificJobDetail({
  pollIntervalMs = DEFAULT_POLL_INTERVAL_MS,
}: ScientificJobDetailProps) {
  const { jobId } = useParams<{ jobId: string }>();
  const [job, setJob] = useState<JobStatusResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!jobId) return;

    let active = true;
    let activeController = new AbortController();
    let pollTimer: number | null = null;
    let pollAttempts = 0;

    const loadJob = async (isInitialLoad: boolean) => {
      if (!active) return;
      pollAttempts += 1;

      if (isInitialLoad) {
        setLoading(true);
        setError(null);
        setJob(null);
      }

      activeController = new AbortController();

      try {
        const response = await executionsService.getJobStatus(
          jobId,
          activeController.signal
        );
        if (!active) return;

        setJob(response);
        setError(null);

        if (isInProgressStatus(response.status)) {
          if (pollAttempts >= MAX_POLL_ATTEMPTS) {
            setError(
              'El sondeo automático se detuvo después de 40 consultas. Vuelve a cargar la vista para consultar el estado actualizado.'
            );
            return;
          }

          pollTimer = window.setTimeout(() => {
            void loadJob(false);
          }, pollIntervalMs);
        }
      } catch (loadError) {
        if (active && !activeController.signal.aborted) {
          setError(
            loadError instanceof Error
              ? loadError.message
              : 'No se pudo cargar el detalle del trabajo.'
          );
        }
      } finally {
        if (active && isInitialLoad) {
          setLoading(false);
        }
      }
    };

    void loadJob(true);

    return () => {
      active = false;
      activeController.abort();
      if (pollTimer !== null) {
        window.clearTimeout(pollTimer);
      }
    };
  }, [jobId, pollIntervalMs]);

  const resolvedDatasetVersionId = job ? resolveDatasetVersionId(job) : null;

  const extraResultEntries = job?.result
    ? Object.entries(job.result).filter(
        ([key]) => !STRUCTURED_RESULT_KEYS.has(key)
      )
    : [];
  const normalizedWarnings = normalizeWarnings(job?.result?.warnings);
  const scientificWarnings = job?.result
    ? getScientificWarningsList(job.result)
    : [];
  const pilotReport = job?.result
    ? parsePilotReport(job.result.pilot_report)
    : null;
  const baselinePrediction =
    job?.result?.baseline?.prediction_value ?? job?.result?.prediction_value;
  const pointPredictionSource = job?.result?.predictions;
  const pointPredictions = useMemo(
    () =>
      isPointPredictionList(pointPredictionSource)
        ? pointPredictionSource.filter(
            (prediction): prediction is PointPredictionItem =>
              typeof prediction === 'object' && prediction !== null
          )
        : [],
    [pointPredictionSource]
  );
  const mappedPredictions = useMemo(
    () => pointPredictions.filter(hasValidCoordinates),
    [pointPredictions]
  );
  const pointGeometries = useMemo<FeatureCollection<Geometry> | null>(() => {
    if (mappedPredictions.length === 0) return null;
    return {
      type: 'FeatureCollection',
      features: mappedPredictions.map((prediction) => ({
        type: 'Feature',
        geometry: {
          type: 'Point',
          coordinates: [prediction.longitude, prediction.latitude],
        },
        properties: {
          point_id: prediction.point_id ?? null,
          station_name:
            prediction.station_name ?? prediction.station_code ?? null,
        },
      })),
    };
  }, [mappedPredictions]);
  const mapCenter = useMemo<[number, number] | null>(() => {
    if (mappedPredictions.length === 0) return null;
    const coordinateTotals = mappedPredictions.reduce(
      (totals, prediction) => ({
        longitude: totals.longitude + prediction.longitude,
        latitude: totals.latitude + prediction.latitude,
      }),
      { longitude: 0, latitude: 0 }
    );
    return [
      coordinateTotals.longitude / mappedPredictions.length,
      coordinateTotals.latitude / mappedPredictions.length,
    ];
  }, [mappedPredictions]);
  const mapZoom = useMemo(() => {
    if (mappedPredictions.length < 2) return 12;
    const bounds = mappedPredictions.reduce(
      (current, prediction) => ({
        minLatitude: Math.min(current.minLatitude, prediction.latitude),
        maxLatitude: Math.max(current.maxLatitude, prediction.latitude),
        minLongitude: Math.min(current.minLongitude, prediction.longitude),
        maxLongitude: Math.max(current.maxLongitude, prediction.longitude),
      }),
      {
        minLatitude: mappedPredictions[0].latitude,
        maxLatitude: mappedPredictions[0].latitude,
        minLongitude: mappedPredictions[0].longitude,
        maxLongitude: mappedPredictions[0].longitude,
      }
    );
    const span = Math.max(
      bounds.maxLatitude - bounds.minLatitude,
      bounds.maxLongitude - bounds.minLongitude
    );
    return span === 0
      ? 12
      : Math.max(3, Math.min(12, Math.floor(Math.log2(360 / span)) - 1));
  }, [mappedPredictions]);

  const resolvedVersion =
    job?.result?.version ??
    job?.result?.model_version_id ??
    job?.result?.dataset_version_id ??
    job?.model_version_id ??
    job?.dataset_version_id;
  const resolvedModelId = job
    ? resolveEvidenceId(
        job.result?.model_id ?? job.result?.model_version_id,
        job.model_version_id ?? job.config?.model_id
      )
    : null;
  const resolvedModelName = job
    ? resolveEvidenceId(
        job.result?.model_name ?? job.result?.model,
        job.config?.model_name
      )
    : null;
  const resolvedTrainingJobId = job
    ? resolveEvidenceId(
        job.result?.training_job_id ?? job.result?.model_artifact?.job_id,
        job.config?.training_job_id
      )
    : null;
  const resolvedDatasetId = job
    ? resolveEvidenceId(job.result?.dataset_id, job.config?.dataset_id)
    : null;

  const resultStatusKey = job?.result?.status as
    JobStatusResponse['status'] | undefined;
  const resultStatusLabel =
    resultStatusKey && resultStatusKey in statusPresentation
      ? statusPresentation[resultStatusKey].label
      : (job?.result?.status ??
        statusPresentation[job?.status ?? 'queued'].label);

  const handleDownloadPilotReport = () => {
    if (!job?.result?.pilot_report) return;
    const markdown = buildPilotReportMarkdown(job, job.result.pilot_report);
    if (!markdown) return;
    const filename = buildPilotReportFilename(job);
    const blob = new Blob([markdown], { type: 'text/markdown;charset=utf-8' });
    const createObjectURL =
      typeof URL.createObjectURL === 'function' ? URL.createObjectURL : null;
    const revokeObjectURL =
      typeof URL.revokeObjectURL === 'function' ? URL.revokeObjectURL : null;

    const anchor = document.createElement('a');
    if (createObjectURL) {
      const objectUrl = createObjectURL(blob);
      anchor.href = objectUrl;
      anchor.download = filename;
      document.body.appendChild(anchor);
      anchor.click();
      document.body.removeChild(anchor);
      if (revokeObjectURL) {
        revokeObjectURL(objectUrl);
      }
      return;
    }
    anchor.href = `data:text/markdown;charset=utf-8,${encodeURIComponent(markdown)}`;
    anchor.download = filename;
    document.body.appendChild(anchor);
    anchor.click();
    document.body.removeChild(anchor);
  };

  return (
    <div className="content-container">
      <header className="page-head">
        <div>
          <span className="eyebrow">Trazabilidad científica</span>
          <h1>Detalle del experimento</h1>
          <p className="subtitle">Trabajo {jobId ?? 'no identificado'}</p>
        </div>
        <Link to="/lakes" className="btn btn-secondary">
          Volver a lagos
        </Link>
      </header>

      {!jobId ? (
        <div className="status-banner danger" role="alert">
          No se indicó el identificador del trabajo.
        </div>
      ) : loading ? (
        <p role="status">Cargando detalle del trabajo...</p>
      ) : error && !job ? (
        <div className="status-banner danger" role="alert">
          {error}
        </div>
      ) : job ? (
        <main className="grid">
          {error && (
            <div className="status-banner danger detail-full" role="alert">
              {error}
            </div>
          )}
          <section className="card">
            <div className="card-head">
              {job.result?.pilot_report && (
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={handleDownloadPilotReport}
                >
                  Descargar informe (.md)
                </button>
              )}
              <h2>Estado del experimento</h2>
              <span className={statusPresentation[job.status].className}>
                <span aria-hidden="true">
                  {statusPresentation[job.status].icon}
                </span>{' '}
                {statusPresentation[job.status].label}
              </span>
            </div>
            <div className="card-body grid">
              {isInProgressStatus(job.status) && (
                <p className="card-note" role="status">
                  Consultando estado del worker automáticamente hasta recibir el
                  resultado persistido.
                </p>
              )}
              <div className="detail">
                <span>ID del trabajo</span>
                <span className="code-pill">
                  {job.job_id ?? job.id ?? jobId}
                </span>
              </div>
              <div className="detail">
                <span>Tipo</span>
                <b>{job.job_type}</b>
              </div>
              <div className="detail">
                <span>Creado</span>
                <b>{new Date(job.created_at).toLocaleString()}</b>
              </div>
              {job.completed_at && (
                <div className="detail">
                  <span>Finalizado</span>
                  <b>{new Date(job.completed_at).toLocaleString()}</b>
                </div>
              )}
              {job.status === 'failed' && job.error_message && (
                <div className="status-banner danger" role="alert">
                  {job.error_message}
                </div>
              )}
            </div>
          </section>

          <section className="card">
            <div className="card-head">
              <h2>Trazabilidad</h2>
            </div>
            <div className="card-body grid">
              <div className="detail">
                <span>Versión del dataset</span>
                {resolvedDatasetVersionId ? (
                  <span className="code-pill">{resolvedDatasetVersionId}</span>
                ) : (
                  <b>No informada por la API</b>
                )}
                {resolvedDatasetVersionId && (
                  <button type="button" className="btn btn-secondary" disabled>
                    Abrir manifiesto
                  </button>
                )}
                <p className="card-note">
                  El enlace al manifiesto aún no está disponible en la API.
                </p>
              </div>

              <div className="detail">
                <span>Configuración registrada</span>
                {Object.entries(job.config ?? {}).length > 0 ? (
                  <dl className="traceability-list">
                    {Object.entries(job.config ?? {}).map(([key, value]) => (
                      <div key={key}>
                        <dt>{key}</dt>
                        <dd>{displayValue(value)}</dd>
                      </div>
                    ))}
                  </dl>
                ) : (
                  <b>Sin configuración informada</b>
                )}
              </div>

              <div className="detail">
                <span>Versión del modelo asociada</span>
                {job.model_version_id ? (
                  <span className="code-pill">{job.model_version_id}</span>
                ) : (
                  <b>No informada por la API</b>
                )}
                {job.model_version_id && (
                  <button type="button" className="btn btn-secondary" disabled>
                    Abrir artefacto
                  </button>
                )}
                <p className="card-note">
                  El enlace al artefacto autorizado aún no está disponible en la
                  API.
                </p>
              </div>
            </div>
          </section>

          {job.result && (
            <section className="card" aria-labelledby="job-result-heading">
              <div className="card-head">
                <h2 id="job-result-heading">Resultado</h2>
              </div>
              <div className="card-body grid">
                {job.job_type === 'estimation' && (
                  <>
                    <h3 className="detail-full">Evidencia de origen</h3>
                    <div className="detail">
                      <span>Modelo utilizado</span>
                      <b>
                        {resolvedModelName ?? 'Nombre no informado'}
                        {resolvedModelId ? ` (${resolvedModelId})` : ''}
                      </b>
                    </div>
                    <div className="detail">
                      <span>Entrenamiento de origen</span>
                      {resolvedTrainingJobId ? (
                        <Link
                          to={`/scientific/jobs/${encodeURIComponent(
                            resolvedTrainingJobId
                          )}`}
                        >
                          Ver entrenamiento {resolvedTrainingJobId}
                        </Link>
                      ) : (
                        <b>No informado por la API</b>
                      )}
                    </div>
                    <div className="detail">
                      <span>Dataset de origen</span>
                      <b>{resolvedDatasetId ?? 'No informado por la API'}</b>
                    </div>
                    <div className="detail">
                      <span>Versión del dataset de origen</span>
                      <b>
                        {resolvedDatasetVersionId ?? 'No informada por la API'}
                      </b>
                    </div>
                  </>
                )}

                {job.job_type === 'training' &&
                  isStructuredTrainingResult(job.result) && (
                    <>
                      <h3 className="detail-full">
                        Métricas frente al baseline
                      </h3>

                      <div className="detail">
                        <span>Modelo evaluado</span>
                        <b>{job.result.model ?? 'baseline'}</b>
                      </div>

                      {job.result.baseline?.strategy && (
                        <div className="detail">
                          <span>Estrategia baseline</span>
                          <b>{job.result.baseline.strategy}</b>
                        </div>
                      )}

                      {job.result.baseline?.target_variable && (
                        <div className="detail">
                          <span>Variable objetivo baseline</span>
                          <b>{job.result.baseline.target_variable}</b>
                        </div>
                      )}

                      <div className="detail">
                        <span>Versión</span>
                        {resolvedVersion ? (
                          <span className="code-pill">{resolvedVersion}</span>
                        ) : (
                          <b>No informada</b>
                        )}
                      </div>

                      <div className="detail">
                        <span>Estado del resultado</span>
                        <b>{resultStatusLabel}</b>
                      </div>

                      <div className="detail">
                        <span>MAE</span>
                        <b>{formatMetric(job.result.metrics?.mae)}</b>
                      </div>

                      <div className="detail">
                        <span>RMSE</span>
                        <b>{formatMetric(job.result.metrics?.rmse)}</b>
                      </div>

                      {typeof baselinePrediction === 'number' && (
                        <div className="detail">
                          <span>Predicción baseline</span>
                          <b>{formatMetric(baselinePrediction)}</b>
                        </div>
                      )}

                      <div className="detail">
                        <span>Tamaño de entrenamiento</span>
                        <b>
                          {formatSampleCount(
                            job.result.baseline?.train_sample_count
                          )}
                        </b>
                      </div>

                      <div className="detail">
                        <span>Tamaño de evaluación</span>
                        <b>
                          {formatSampleCount(
                            job.result.baseline?.validation_sample_count
                          )}
                        </b>
                      </div>

                      <div className="detail detail-full">
                        <span>Condición experimental</span>
                        <b>{getExperimentalCondition(job.result)}</b>
                      </div>

                      <h3 className="detail-full">Procedencia de datos</h3>
                      <div className="detail">
                        <span>Origen declarado</span>
                        <b>
                          {job.result.provenance
                            ? (datasetOriginLabels[
                                job.result.provenance.origin
                              ] ?? 'Desconocido')
                            : 'No informado por la API'}
                        </b>
                      </div>
                      <div className="detail">
                        <span>Dataset de origen</span>
                        <b>
                          {job.result.provenance?.dataset_id ??
                            'No informado por la API'}
                        </b>
                      </div>
                      <div className="detail">
                        <span>Versión del dataset</span>
                        <b>
                          {job.result.provenance?.version_number ??
                            'No informada'}
                          {job.result.provenance?.version_id
                            ? ` (${job.result.provenance.version_id})`
                            : ''}
                        </b>
                      </div>
                      {job.result.provenance && (
                        <>
                          <div className="detail">
                            <span>Checksum del manifiesto</span>
                            <span className="code-pill">
                              {job.result.provenance.manifest_checksum}
                            </span>
                          </div>
                          {job.result.provenance.pilot_fixture &&
                            (job.result.provenance.pilot_fixture.dataset_version ||
                              job.result.provenance.pilot_fixture.scene_identifier ||
                              typeof job.result.provenance.pilot_fixture.random_seed ===
                                'number') && (
                            <div className="detail detail-full">
                              <span>Fixture piloto</span>
                              <dl className="traceability-list">
                                {job.result.provenance.pilot_fixture
                                  .dataset_version && (
                                  <div>
                                    <dt>Versión fixture</dt>
                                    <dd>
                                      {
                                        job.result.provenance.pilot_fixture
                                          .dataset_version
                                      }
                                    </dd>
                                  </div>
                                )}
                                {job.result.provenance.pilot_fixture
                                  .scene_identifier && (
                                  <div>
                                    <dt>Escena piloto</dt>
                                    <dd>
                                      {
                                        job.result.provenance.pilot_fixture
                                          .scene_identifier
                                      }
                                    </dd>
                                  </div>
                                )}
                                {typeof job.result.provenance.pilot_fixture
                                  .random_seed === 'number' && (
                                  <div>
                                    <dt>Semilla aleatoria</dt>
                                    <dd>
                                      {
                                        job.result.provenance.pilot_fixture
                                          .random_seed
                                      }
                                    </dd>
                                  </div>
                                )}
                              </dl>
                            </div>
                          )}
                          <div className="detail detail-full">
                            <span>Fuentes</span>
                            {Array.isArray(job.result.provenance.sources) &&
                            job.result.provenance.sources.length > 0 ? (
                              <ul className="traceability-list">
                                {job.result.provenance.sources.map((source) => (
                                  <li key={source.id}>
                                    {source.source_name ?? source.id}
                                    {source.is_synthetic
                                      ? ' — sintética'
                                      : ' — no marcada como sintética'}
                                    {source.is_experimental
                                      ? ' — experimental'
                                      : ''}
                                  </li>
                                ))}
                              </ul>
                            ) : (
                              <b>No informadas por el manifiesto</b>
                            )}
                          </div>
                        </>
                      )}

                      <h3 className="detail-full">
                        Limitaciones científicas
                      </h3>
                      <div className="detail detail-full">
                        {normalizeLimitations(job.result.limitations).length ? (
                          <ul className="traceability-list">
                            {normalizeLimitations(job.result.limitations).map(
                              (limitation) => (
                                <li key={limitation}>{limitation}</li>
                              )
                            )}
                          </ul>
                        ) : (
                          <b>No informadas por la API</b>
                        )}
                      </div>

                      <div className="detail">
                        <span>Advertencias</span>
                        {normalizedWarnings.length > 0 ? (
                          <ul className="traceability-list">
                            {normalizedWarnings.map((warning) => (
                              <li key={warning}>{warning}</li>
                            ))}
                          </ul>
                        ) : (
                          <b>Sin advertencias</b>
                        )}
                      </div>
                    </>
                  )}

                <div
                  className="detail detail-full"
                  role="region"
                  aria-labelledby="result-scientific-warnings-heading"
                >
                  <h3 id="result-scientific-warnings-heading">
                    Advertencias científicas
                  </h3>
                  <ul className="traceability-list">
                    {scientificWarnings.map((item) => (
                      <li key={item.label}>
                        <strong>{item.label}:</strong> {item.text}
                      </li>
                    ))}
                  </ul>
                </div>

                {extraResultEntries.map(([key, value]) => (
                  <div className="detail" key={key}>
                    <span>{key}</span>
                    <b>{displayValue(value)}</b>
                  </div>
                ))}
              </div>
            </section>
          )}
          {pilotReport && (
            <section className="card" aria-labelledby="pilot-report-heading">
              <div className="card-head">
                <h2 id="pilot-report-heading">Informe piloto</h2>
              </div>
              <div className="card-body grid">
                <div className="detail">
                  <span>Modelo del informe</span>
                  <b>{pilotReport.method?.model ?? 'No informado'}</b>
                </div>
                <div className="detail">
                  <span>Variable objetivo</span>
                  <b>{pilotReport.method?.target_variable ?? 'No informada'}</b>
                </div>
                <div className="detail">
                  <span>Versión de dataset</span>
                  <b>
                    {pilotReport.provenance?.dataset_version_id ??
                      'No informada'}
                  </b>
                </div>
                <div className="detail">
                  <span>Versión de modelo</span>
                  <b>
                    {pilotReport.provenance?.model_version_id ??
                      'No informada'}
                  </b>
                </div>
                {typeof pilotReport.results?.prediction_value === 'number' && (
                  <div className="detail">
                    <span>Predicción del informe</span>
                    <b>{formatMetric(pilotReport.results.prediction_value)}</b>
                  </div>
                )}
                {normalizeLimitations(pilotReport.limitations).length > 0 && (
                  <div className="detail detail-full">
                    <span>Limitaciones del informe</span>
                    <ul className="traceability-list">
                      {normalizeLimitations(pilotReport.limitations).map(
                        (limitation) => (
                          <li key={limitation}>{limitation}</li>
                        )
                      )}
                    </ul>
                  </div>
                )}
                <div
                  className="detail detail-full"
                  role="region"
                  aria-labelledby="pilot-report-warnings-heading"
                >
                  <h3 id="pilot-report-warnings-heading">
                    Advertencias científicas del informe
                  </h3>
                  <ul className="traceability-list">
                    {scientificWarnings.map((item) => (
                      <li key={item.label}>
                        <strong>{item.label}:</strong> {item.text}
                      </li>
                    ))}
                  </ul>
                </div>
              </div>
            </section>
          )}
          {job.job_type === 'estimation' && job.status === 'completed' && (
            <section className="card">
              <div className="card-head">
                <h2>Resultados por punto</h2>
              </div>
              <div className="card-body">
                {pointGeometries && mapCenter ? (
                  <>
                    <h3 id="estimation-map-heading">
                      Mapa de puntos de estimación
                    </h3>
                    <p className="card-note">
                      El mapa muestra los puntos con coordenadas válidas. La
                      tabla incluye todas las predicciones recibidas.
                    </p>
                    <div
                      className="estimation-map"
                      role="region"
                      aria-labelledby="estimation-map-heading"
                    >
                      <BaseMap
                        center={mapCenter}
                        zoom={mapZoom}
                        geometries={pointGeometries}
                        interactive={false}
                      />
                    </div>
                  </>
                ) : (
                  <p className="card-note" role="status">
                    No hay coordenadas válidas para mostrar en el mapa.
                  </p>
                )}

                {pointPredictions.length === 0 ? (
                  <p className="card-note" role="status">
                    La estimación no contiene resultados por punto.
                  </p>
                ) : (
                  <div className="table-wrap">
                    <table>
                      <caption className="sr-only">
                        Estimaciones puntuales de la escena
                      </caption>
                      <thead>
                        <tr>
                          <th scope="col">Estación / Coordenada</th>
                          <th scope="col">Valor</th>
                          <th scope="col">Unidad</th>
                          <th scope="col">Advertencia</th>
                        </tr>
                      </thead>
                      <tbody>
                        {pointPredictions.map((item, index) => {
                          const stationLabel =
                            item.station_name ??
                            item.station_code ??
                            item.point_id ??
                            null;
                          const coordinates = formatCoordinates(
                            item.latitude,
                            item.longitude
                          );
                          const rawValue = item.predicted_value ?? item.value;
                          const unit =
                            item.unit?.trim() ||
                            job.result?.unit?.trim() ||
                            'Sin unidad';
                          const warning =
                            item.warning?.trim() ||
                            (item.warnings?.length
                              ? item.warnings.join('; ')
                              : null) ||
                            (job.result?.warnings?.length
                              ? job.result.warnings.join('; ')
                              : null) ||
                            'Sin advertencias';
                          const rowKey =
                            item.point_id ??
                            item.station_code ??
                            item.station_name ??
                            `${item.latitude ?? 'na'}-${item.longitude ?? 'na'}-${index}`;


                          return (
                            <tr key={rowKey}>
                              <td>
                                <div>{stationLabel ?? 'No disponible'}</div>
                                {coordinates && (
                                  <div className="cell-sub">
                                    {coordinates}
                                  </div>
                                )}
                              </td>
                              <td>{formatPointValue(rawValue)}</td>
                              <td>{unit}</td>
                              <td>{warning}</td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </section>
          )}
        </main>
      ) : null}
    </div>
  );
}
