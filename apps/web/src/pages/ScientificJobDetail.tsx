import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useLocation, useParams } from 'react-router-dom';
import type { FeatureCollection, Geometry } from 'geojson';
import BaseMap from '../components/Map/BaseMap';
import { PageState } from '../components/PageState';
import {
  ApiError,
  getApiErrorCorrelationId,
  isRetryableQueryError,
} from '../services/apiClient';
import { PilotReportPanel } from '../components/PilotReportPanel';
import { executionsService } from '../services/executions';
import {
  pilotReportsService,
  resolvePilotReportId,
} from '../services/pilotReports';
import type { SavedPilotReport } from '../services/pilotReports';
import {
  buildPilotReportFilename,
  buildPilotReportMarkdown,
} from '../services/pilotReportMarkdown';
import {
  buildPilotReferenceIndexFromJob,
  downloadPilotReferenceIndex,
} from '../services/pilotReferenceIndex';
import {
  formatCount,
  formatScientificMeasurement,
  resolvePrecision,
  resolveUnit,
} from '../services/scientificMeasurement';
import type { FormattedMeasurement } from '../services/scientificMeasurement';
import type {
  JobStatusResponse,
  PointPredictionItem,
  TrainingJobResult,
} from '../services/executions';
import {
  buildEstimationDetail,
  RN10_WARNING,
  type EstimationDetail,
} from '../services/estimations';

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

interface JobLoadError {
  message: string;
  correlationId: string | null;
  retryable: boolean;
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
  'usage_limits',
  'unit',
  'precision',
  'unidad',
  'uncertainty',
  'uncertainty_calibrated',
  'point_count',
  'points',
  'model_id',
  'model_name',
  'training_job_id',
  'dataset_id',
  'model_artifact',
  'artifact_checksum',
  'message',
  'estimated_value',
  'value',
  'chlorophyll_a',
  'clorofila_a',
  'acquisition_date',
  'scene_identifier',
  'provenance',
  'limitations',
  'reproducibility',
  'pilot_report',
  'pilot_report_id',
  'report_id',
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

function formatPilotReportMetric(value: number): string {
  if (!Number.isFinite(value)) {
    return 'No disponible';
  }
  return Number.isInteger(value) ? String(value) : value.toFixed(4);
}

function MeasurementValue({
  measurement,
  showUnit = true,
}: {
  measurement: FormattedMeasurement;
  showUnit?: boolean;
}) {
  const hasNumber =
    measurement.status === 'valid' || measurement.status === 'zero';
  return (
    <>
      <b data-measurement-status={measurement.status}>{measurement.text}</b>
      {showUnit && hasNumber && (
        <>
          {' '}
          <span className="cell-sub">{measurement.unitText}</span>
        </>
      )}
    </>
  );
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

function formatEstimationValue(value: number | null): string {
  if (value === null || !Number.isFinite(value)) {
    return 'No disponible';
  }
  return String(Number(value.toFixed(4)));
}

function formatDateTimeValue(value: string | null | undefined): string {
  if (!value) {
    return 'No disponible';
  }
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? 'No disponible' : parsed.toLocaleString();
}

function estimationValueLabel(estimation: EstimationDetail): string {
  if (estimation.value !== null) {
    return estimation.unit
      ? `${formatEstimationValue(estimation.value)} ${estimation.unit}`
      : `${formatEstimationValue(
          estimation.value
        )} (unidad no informada por la API)`;
  }
  if (estimation.status === 'queued' || estimation.status === 'running') {
    return 'Pendiente de cálculo';
  }
  if (estimation.status === 'failed') {
    return 'No disponible por fallo del trabajo';
  }
  return 'No disponible';
}

function formatUncertainty(estimation: EstimationDetail): string {
  const { uncertainty, unit } = estimation;
  const uncertaintyUnit = uncertainty.unit ?? unit;
  const unitSuffix = uncertaintyUnit
    ? ` ${uncertaintyUnit}`
    : ' (unidad no informada por la API)';

  if (uncertainty.lower !== null && uncertainty.upper !== null) {
    return `Intervalo ${formatEstimationValue(
      uncertainty.lower
    )} – ${formatEstimationValue(uncertainty.upper)}${unitSuffix}${
      uncertainty.calibrated ? ' (calibrada)' : ' (no calibrada)'
    }`;
  }

  if (uncertainty.value !== null) {
    return `± ${formatEstimationValue(uncertainty.value)}${unitSuffix}${
      uncertainty.calibrated ? ' (calibrada)' : ' (no calibrada)'
    }`;
  }

  if (uncertainty.mae !== null || uncertainty.rmse !== null) {
    const metricParts = [
      uncertainty.mae !== null
        ? `MAE ${formatEstimationValue(uncertainty.mae)}${unitSuffix}`
        : null,
      uncertainty.rmse !== null
        ? `RMSE ${formatEstimationValue(uncertainty.rmse)}${unitSuffix}`
        : null,
    ].filter((part): part is string => part !== null);
    return `Error del modelo: ${metricParts.join(', ')}. No es un intervalo de confianza calibrado.`;
  }

  return 'No informada por la API. El resultado no incluye un intervalo de confianza calibrado.';
}

function isMissingOrganizationHeaderError(error: ApiError): boolean {
  const details =
    typeof error.details === 'string'
      ? error.details
      : error.details
        ? JSON.stringify(error.details)
        : '';
  return /x-organization-id|organization[_\s-]?id|identificador de organizaci[oó]n/i.test(
    `${error.message} ${details}`
  );
}

function resolveLoadErrorMessage(
  error: unknown,
  isEstimation: boolean
): string {
  if (error instanceof ApiError) {
    if (error.status === 401) {
      return 'Tu sesión expiró o no es válida. Inicia sesión nuevamente.';
    }
    if (error.status === 403) {
      return isEstimation
        ? 'No tienes permisos para consultar esta estimación.'
        : 'No tienes permisos para consultar este trabajo.';
    }
    if (error.status === 404) {
      return isEstimation
        ? 'No se encontró la estimación solicitada o no pertenece a tu organización.'
        : 'No se encontró el trabajo solicitado o no pertenece a tu organización.';
    }
    if (error.status === 422) {
      if (isMissingOrganizationHeaderError(error)) {
        return 'No se pudo identificar tu organización. Inicia sesión nuevamente o selecciona una organización activa.';
      }
      return isEstimation
        ? 'El identificador de la estimación no es válido.'
        : 'El identificador del trabajo no es válido.';
    }
    if (error.status === 503) {
      return isEstimation
        ? 'El servicio de estimaciones no está disponible. Intenta nuevamente en unos segundos.'
        : 'El servicio de trabajos científicos no está disponible. Intenta nuevamente en unos segundos.';
    }
    if (error.isNetworkError) {
      return 'No se pudo conectar con la API. Revisa tu conexión e inténtalo nuevamente.';
    }
    return error.message;
  }

  return error instanceof Error
    ? error.message
    : isEstimation
      ? 'No se pudo cargar el detalle de la estimación.'
      : 'No se pudo cargar el detalle del trabajo.';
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
  const { pathname } = useLocation();
  const isEstimationRoute = pathname.startsWith('/estimations');
  const [job, setJob] = useState<JobStatusResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<JobLoadError | null>(null);
  const [isRetrying, setIsRetrying] = useState(false);
  const [retryRequest, setRetryRequest] = useState<{
    jobId: string;
    token: number;
  } | null>(null);
  const handledRetryTokenRef = useRef(0);
  const [reportPanelOpen, setReportPanelOpen] = useState(false);
  const [savedPilotReport, setSavedPilotReport] =
    useState<SavedPilotReport | null>(null);
  const [pilotReportLoading, setPilotReportLoading] = useState(false);
  const [pilotReportError, setPilotReportError] = useState<string | null>(null);
  const [pilotReportReloadTick, setPilotReportReloadTick] = useState(0);

  useEffect(() => {
    if (!jobId) return;

    const isManualRetry = Boolean(
      retryRequest &&
        retryRequest.jobId === jobId &&
        retryRequest.token > handledRetryTokenRef.current
    );
    let active = true;
    let activeController = new AbortController();
    let pollTimer: number | null = null;
    let pollAttempts = 0;

    const loadJob = async (isInitialLoad: boolean) => {
      if (!active) return;
      pollAttempts += 1;

      if (isInitialLoad) {
        if (isManualRetry) {
          setIsRetrying(true);
        } else {
          setLoading(true);
          setError(null);
          setJob(null);
          setReportPanelOpen(false);
          setSavedPilotReport(null);
          setPilotReportLoading(false);
          setPilotReportError(null);
        }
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
            setError({
              message:
                'El sondeo automático se detuvo después de 40 consultas. Vuelve a cargar la vista para consultar el estado actualizado.',
              correlationId: null,
              retryable: true,
            });
            return;
          }

          pollTimer = window.setTimeout(() => {
            void loadJob(false);
          }, pollIntervalMs);
        }
      } catch (loadError) {
        if (active && !activeController.signal.aborted) {
          setError({
            message: resolveLoadErrorMessage(loadError, isEstimationRoute),
            correlationId: getApiErrorCorrelationId(loadError),
            retryable: isRetryableQueryError(loadError),
          });
        }
      } finally {
        if (active && isInitialLoad) {
          // Se marca como atendido solo al completar la carga activa: en
          // StrictMode el primer montaje se aborta y el segundo debe seguir
          // reconociendo el mismo token como reintento manual.
          if (isManualRetry && retryRequest) {
            handledRetryTokenRef.current = retryRequest.token;
          }
          setLoading(false);
          setIsRetrying(false);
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
  }, [jobId, pollIntervalMs, isEstimationRoute, retryRequest, setError]);

  const handleRetry = () => {
    if (!jobId || isRetrying) return;
    setIsRetrying(true);
    setRetryRequest((current) => ({
      jobId,
      // Monotónico entre trabajos: reiniciarlo por jobId haría `1 > 1` falso
      // tras navegar y el reintento limpiaría la ficha (setJob(null)).
      token: (current?.token ?? 0) + 1,
    }));
  };

  const isEstimationView = job
    ? job.job_type === 'estimation'
    : isEstimationRoute;
  const estimation = useMemo(
    () => (job && job.job_type === 'estimation' ? buildEstimationDetail(job) : null),
    [job]
  );
  const resolvedDatasetVersionId = job ? resolveDatasetVersionId(job) : null;
  const resolvedPilotReportId = job ? resolvePilotReportId(job) : null;

  useEffect(() => {
    if (!reportPanelOpen || !job || !resolvedPilotReportId) return;

    let active = true;
    const controller = new AbortController();

    const loadPilotReport = async () => {
      setPilotReportLoading(true);
      setPilotReportError(null);

      try {
        const loadedReport = await pilotReportsService.getPilotReportById(
          resolvedPilotReportId,
          controller.signal,
        );
        if (!active) return;
        setSavedPilotReport(loadedReport);
      } catch (reportLoadError) {
        if (active && !controller.signal.aborted) {
          setSavedPilotReport(null);
          setPilotReportError(
            reportLoadError instanceof Error
              ? reportLoadError.message
              : 'No se pudo cargar el informe piloto.',
          );
        }
      } finally {
        if (active) {
          setPilotReportLoading(false);
        }
      }
    };

    void loadPilotReport();

    return () => {
      active = false;
      controller.abort();
    };
  }, [reportPanelOpen, job, resolvedPilotReportId, pilotReportReloadTick]);
  const processingRevision =
    job?.result?.reproducibility?.processing_revision?.trim() || null;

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
  const pointPredictionSource =
    job?.result?.points ?? job?.result?.predictions;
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

  // Los entrenamientos reales suelen informar la unidad solo en el informe piloto.
  const resultUnit = resolveUnit(
    job?.result?.unit,
    job?.result?.unidad,
    job?.result?.pilot_report?.results?.unit
  );
  const resultPrecision = resolvePrecision(job?.result?.precision);
  const formatResultMeasurement = (value: unknown) =>
    formatScientificMeasurement(value, {
      unit: resultUnit,
      precision: resultPrecision,
    });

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

  const handleDownloadPilotReferenceIndex = (format: 'json' | 'markdown') => {
    if (!job) return;
    const referenceIndex = buildPilotReferenceIndexFromJob(job, savedPilotReport);
    downloadPilotReferenceIndex(referenceIndex, format);
  };

  return (
    <div className="content-container">
      <header className="page-head">
        <div>
          <span className="eyebrow">Trazabilidad científica</span>
          <h1>
            {isEstimationView ? 'Detalle de la estimación' : 'Detalle del experimento'}
          </h1>
          <p className="subtitle">
            {isEstimationView ? 'Estimación' : 'Trabajo'} {jobId ?? 'no identificado'}
          </p>
        </div>
        <Link to="/lakes" className="btn btn-secondary">
          Volver a lagos
        </Link>
      </header>

      {!jobId ? (
        <div className="status-banner danger" role="alert">
          {isEstimationView
            ? 'No se indicó el identificador de la estimación.'
            : 'No se indicó el identificador del trabajo.'}
        </div>
      ) : loading ? (
        <p role="status">
          {isEstimationView
            ? 'Cargando detalle de la estimación...'
            : 'Cargando detalle del trabajo...'}
        </p>
      ) : error && !job ? (
        <PageState
          variant="error"
          title={
            isEstimationView
              ? 'No se pudo consultar la estimación'
              : 'No se pudo consultar el trabajo'
          }
          message={error.message}
          onRetry={error.retryable ? handleRetry : undefined}
          isRetrying={isRetrying}
          correlationId={error.correlationId}
        />
      ) : job ? (
        <main className="grid">
          {error && (
            <div
              className={`status-banner ${
                error.retryable ? 'warning' : 'danger'
              } detail-full`}
              role="alert"
              aria-busy={isRetrying || undefined}
            >
              <div>
                <p>{error.message}</p>
                {error.correlationId && (
                  <p className="card-note">
                    Referencia de correlación:{' '}
                    <span className="code-pill">{error.correlationId}</span>
                  </p>
                )}
                {!error.retryable && (
                  <p className="card-note">
                    Este error no admite reintento automático.
                  </p>
                )}
              </div>
              {error.retryable && (
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={handleRetry}
                  disabled={isRetrying}
                  aria-busy={isRetrying || undefined}
                >
                  {isRetrying ? 'Reintentando...' : 'Reintentar'}
                </button>
              )}
            </div>
          )}

          {estimation && (
            <section className="card" aria-labelledby="estimation-summary-heading">
              <div className="card-head">
                <h2 id="estimation-summary-heading">Resumen de la estimación</h2>
                <span className={statusPresentation[estimation.status].className}>
                  <span aria-hidden="true">
                    {statusPresentation[estimation.status].icon}
                  </span>{' '}
                  {statusPresentation[estimation.status].label}
                </span>
              </div>
              <div className="card-body grid">
                <div className="detail">
                  <span>Valor estimado</span>
                  <b>{estimationValueLabel(estimation)}</b>
                </div>
                <div className="detail">
                  <span>Unidad</span>
                  <b>{estimation.unit ?? 'No informada por la API'}</b>
                </div>
                <div className="detail">
                  <span>Fecha de estimación</span>
                  <b>{formatDateTimeValue(estimation.date)}</b>
                </div>
                <div className="detail">
                  <span>Estado</span>
                  <b>{statusPresentation[estimation.status].label}</b>
                </div>
                <div className="detail">
                  <span>Modelo</span>
                  <b>{estimation.model ?? 'No informado por la API'}</b>
                </div>
                <div className="detail">
                  <span>Versión del modelo</span>
                  {estimation.modelVersionId ? (
                    <span className="code-pill">{estimation.modelVersionId}</span>
                  ) : (
                    <b>No informada por la API</b>
                  )}
                </div>
                <div className="detail">
                  <span>Escena</span>
                  {estimation.sceneId ? (
                    <span className="code-pill">{estimation.sceneId}</span>
                  ) : (
                    <b>No informada por la API</b>
                  )}
                </div>
                <div className="detail">
                  <span>Identificador de escena</span>
                  <b>
                    {estimation.sceneIdentifier ??
                      'No informado por la API'}
                  </b>
                </div>
                {estimation.acquisitionDate && (
                  <div className="detail">
                    <span>Fecha de adquisición de la escena</span>
                    <b>{formatDateTimeValue(estimation.acquisitionDate)}</b>
                  </div>
                )}
                <div className="detail detail-full">
                  <span>Incertidumbre</span>
                  <b>{formatUncertainty(estimation)}</b>
                </div>
                <div className="detail detail-full">
                  <span>Límites de uso</span>
                  {estimation.usageLimits.length > 0 ? (
                    <ul className="traceability-list">
                      {estimation.usageLimits.map((limit) => (
                        <li key={limit}>{limit}</li>
                      ))}
                    </ul>
                  ) : (
                    <b>No informados por la API</b>
                  )}
                </div>
                <div className="detail detail-full">
                  <span>Advertencias científicas</span>
                  {estimation.warnings.length > 0 ? (
                    <ul className="traceability-list">
                      {estimation.warnings.map((warning) => (
                        <li key={warning}>{warning}</li>
                      ))}
                    </ul>
                  ) : (
                    <b>Sin advertencias adicionales.</b>
                  )}
                </div>
                <div
                  className="status-banner warning detail-full"
                  role="note"
                  aria-label="Advertencia de interpretación"
                >
                  <div>
                    <strong>Advertencia de interpretación</strong>
                    <p>{RN10_WARNING}</p>
                  </div>
                </div>
              </div>
            </section>
          )}

          <section className="card">
            <div className="card-head">
              <h2>
                {isEstimationView
                  ? 'Estado de la estimación'
                  : 'Estado del experimento'}
              </h2>
              {job.result?.pilot_report && (
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={handleDownloadPilotReport}
                >
                  Descargar informe (.md)
                </button>
              )}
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
                <b>{formatDateTimeValue(job.created_at)}</b>
              </div>
              {job.completed_at && (
                <div className="detail">
                  <span>Finalizado</span>
                  <b>{formatDateTimeValue(job.completed_at)}</b>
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

          {(resolvedPilotReportId || job.status === 'completed') && (
            <section className="card">
              <div className="card-head">
                <h2>Informe piloto</h2>
                <div
                  style={{
                    display: 'flex',
                    gap: '0.5rem',
                    flexWrap: 'wrap',
                    alignItems: 'center',
                  }}
                >
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => handleDownloadPilotReferenceIndex('json')}
                  >
                    Descargar índice (.json)
                  </button>
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => handleDownloadPilotReferenceIndex('markdown')}
                  >
                    Descargar índice (.md)
                  </button>
                  {resolvedPilotReportId ? (
                    <button
                      type="button"
                      className="btn btn-secondary"
                      onClick={() => setReportPanelOpen((prev) => !prev)}
                    >
                      {reportPanelOpen
                        ? 'Ocultar informe piloto'
                        : 'Abrir informe piloto'}
                    </button>
                  ) : (
                    <span className="card-note">No informado</span>
                  )}
                </div>
              </div>
              <div className="card-body grid">
                <div className="detail">
                  <span>Identificador del informe</span>
                  {resolvedPilotReportId ? (
                    <span className="code-pill">{resolvedPilotReportId}</span>
                  ) : (
                    <b>No informado</b>
                  )}
                </div>
                <div className="detail">
                  <span>Disponibilidad</span>
                  <b>{resolvedPilotReportId ? 'Disponible' : 'No informado'}</b>
                </div>
              </div>
            </section>
          )}

          {reportPanelOpen && (
            <PilotReportPanel
              report={savedPilotReport}
              loading={pilotReportLoading}
              error={pilotReportError}
              onRetry={() => setPilotReportReloadTick((tick) => tick + 1)}
              onClose={() => setReportPanelOpen(false)}
            />
          )}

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
                        <span>Revisión del procesamiento</span>
                        {processingRevision ? (
                          <span className="code-pill">{processingRevision}</span>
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
                        <MeasurementValue
                          measurement={formatResultMeasurement(
                            job.result.metrics?.mae
                          )}
                        />
                      </div>

                      <div className="detail">
                        <span>RMSE</span>
                        <MeasurementValue
                          measurement={formatResultMeasurement(
                            job.result.metrics?.rmse
                          )}
                        />
                      </div>

                      {(job.result.baseline ||
                        job.result.prediction_value !== undefined) && (
                          <div className="detail">
                            <span>Predicción baseline</span>
                            <MeasurementValue
                              measurement={formatResultMeasurement(
                                baselinePrediction
                              )}
                            />
                          </div>
                        )}

                      <div className="detail">
                        <span>Tamaño de entrenamiento</span>
                        <MeasurementValue
                          showUnit={false}
                          measurement={formatCount(
                            job.result.baseline?.train_sample_count
                          )}
                        />
                      </div>

                      <div className="detail">
                        <span>Tamaño de evaluación</span>
                        <MeasurementValue
                          showUnit={false}
                          measurement={formatCount(
                            job.result.baseline?.validation_sample_count
                          )}
                        />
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
                    <MeasurementValue
                      measurement={formatResultMeasurement(
                        pilotReport.results.prediction_value
                      )}
                    />
                    <b>
                      {formatPilotReportMetric(
                        pilotReport.results.prediction_value
                      )}
                    </b>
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
                <p className="status-banner warning" role="note">
                  Advertencia: la estimación de clorofila-a no confirma
                  toxicidad ni constituye una alerta sanitaria.
                </p>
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
                    <ul className="card-note" aria-label="Leyenda del mapa">
                      <li>
                        Punto rojo: estimación puntual de clorofila-a en la
                        escena.
                      </li>
                      <li>
                        La escala métrica se muestra en la esquina inferior
                        izquierda del mapa.
                      </li>
                    </ul>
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
                    <p className="card-note" id="measurement-states-note">
                      Cada valor se muestra con la unidad y precisión
                      informadas por la API. «0» es una medición válida en
                      cero, «No informado por la API» indica un dato ausente y
                      «Valor inválido» indica un valor recibido no numérico o
                      no finito.
                    </p>
                    <table aria-describedby="measurement-states-note">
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
                          const rawValue =
                            item.predicted_value ??
                            item.prediction_value ??
                            item.value;
                          const measurement = formatScientificMeasurement(
                            rawValue,
                            {
                              unit: resolveUnit(item.unit, resultUnit),
                              precision: resolvePrecision(
                                item.precision,
                                resultPrecision
                              ),
                            }
                          );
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
                              <td
                                data-measurement-status={measurement.status}
                              >
                                {measurement.text}
                              </td>
                              <td>{measurement.unitText}</td>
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
