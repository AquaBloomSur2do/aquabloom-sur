import './copernicus.css';
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
} from 'react';
import { ApiError } from '../../services/apiClient';
import {
  ACQUISITION_WRITER_ROLES,
  copernicusApi,
  describeCopernicusError,
  describeJobError,
  isJobActive,
} from '../../services/copernicus';
import type {
  AcquisitionJob,
  AcquisitionStatus,
  EstimatePoint,
} from '../../types/copernicus';
import { formatDate, formatDateTime, shortSceneId } from './copernicusDates';

interface SatelliteEstimatesPanelProps {
  lakeId: string;
  /** Rol global del usuario: la API solo deja pedir descargas a algunos roles. */
  role: string;
}

/** Cada cuánto se consulta un trabajo en curso, y cuántas veces como máximo. */
export const POLL_INTERVAL_MS = 5000;
export const MAX_POLLS = 150;

const STATUS_LABELS: Record<string, { text: string; className: string }> = {
  queued: { text: 'En cola', className: 'badge draft' },
  running: { text: 'Procesando', className: 'badge review' },
  succeeded: { text: 'Terminado', className: 'badge validated' },
  failed: { text: 'Falló', className: 'badge reported' },
};

function jobSummary(job: AcquisitionJob): string {
  if (job.status === 'failed') return describeJobError(job.error_code);
  const summary = job.summary;
  if (!summary)
    return job.status === 'running' ? 'Descargando desde Copernicus…' : '—';
  const parts = [
    `${summary.estimates_created ?? 0} estimaciones nuevas`,
    `${summary.quality_rejected ?? 0} rechazadas por calidad`,
  ];
  if (summary.already_available)
    parts.push(`${summary.already_available} ya disponibles`);
  if (summary.stations_without_scenes) {
    parts.push(`${summary.stations_without_scenes} estaciones sin escenas`);
  }
  return parts.join(' · ');
}

interface PanelData {
  status: AcquisitionStatus | null;
  jobs: AcquisitionJob[] | null;
  estimates: EstimatePoint[] | null;
  error: string | null;
}

/** Estado del worker (opcional), trabajos y estimaciones del lago, en paralelo. */
async function loadPanel(
  lakeId: string,
  withStatus: boolean
): Promise<PanelData> {
  const [statusResult, jobsResult, estimatesResult] = await Promise.allSettled([
    withStatus ? copernicusApi.acquisitionStatus() : Promise.resolve(null),
    copernicusApi.listJobs(lakeId),
    copernicusApi.satelliteEstimates(lakeId),
  ]);
  const failed = [statusResult, jobsResult, estimatesResult].find(
    (result): result is PromiseRejectedResult => result.status === 'rejected'
  );
  return {
    status: statusResult.status === 'fulfilled' ? statusResult.value : null,
    jobs: jobsResult.status === 'fulfilled' ? jobsResult.value : null,
    estimates:
      estimatesResult.status === 'fulfilled' ? estimatesResult.value : null,
    error: failed
      ? describeCopernicusError(
          failed.reason,
          'No se pudo consultar el worker satelital.'
        )
      : null,
  };
}

/**
 * Estimaciones Sentinel-2 del lago con el worker satelital: pide la descarga de un
 * período (`POST /lakes/{id}/satellite-jobs`), sigue el trabajo y lista los resultados.
 */
export function SatelliteEstimatesPanel({
  lakeId,
  role,
}: SatelliteEstimatesPanelProps) {
  const [status, setStatus] = useState<AcquisitionStatus | null>(null);
  const [jobs, setJobs] = useState<AcquisitionJob[]>([]);
  const [estimates, setEstimates] = useState<EstimatePoint[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [startDate, setStartDate] = useState('');
  const [endDate, setEndDate] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [pollsLeft, setPollsLeft] = useState(0);
  const mountedRef = useRef(true);

  const canWrite = ACQUISITION_WRITER_ROLES.includes(role.toLowerCase());

  const apply = useCallback((data: PanelData): AcquisitionJob[] => {
    if (!mountedRef.current) return [];
    if (data.status) {
      const next = data.status;
      setStatus(next);
      setStartDate((current) => current || next.suggested_start_date);
      setEndDate((current) => current || next.suggested_end_date);
    }
    if (data.jobs) setJobs(data.jobs);
    if (data.estimates) setEstimates(data.estimates);
    setLoadError(data.error);
    return data.jobs ?? [];
  }, []);

  const refresh = useCallback(
    async (options: { withStatus?: boolean } = {}) =>
      apply(await loadPanel(lakeId, Boolean(options.withStatus))),
    [apply, lakeId]
  );

  useEffect(() => {
    mountedRef.current = true;
    loadPanel(lakeId, true).then((data) => {
      const loaded = apply(data);
      if (!mountedRef.current) return;
      setIsLoading(false);
      if (loaded.some(isJobActive)) setPollsLeft(MAX_POLLS);
    });
    return () => {
      mountedRef.current = false;
    };
  }, [apply, lakeId]);

  // Mientras haya un trabajo en cola o en proceso, se vuelve a consultar.
  useEffect(() => {
    if (pollsLeft <= 0) return;
    const timer = window.setTimeout(() => {
      void refresh().then((loaded) => {
        if (!mountedRef.current) return;
        setPollsLeft(loaded.some(isJobActive) ? pollsLeft - 1 : 0);
      });
    }, POLL_INTERVAL_MS);
    return () => window.clearTimeout(timer);
  }, [pollsLeft, refresh]);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!status) return;
    if (startDate > endDate) {
      setSubmitError('La fecha inicial debe ser anterior o igual a la final.');
      return;
    }
    setIsSubmitting(true);
    setSubmitError(null);
    setNotice(null);
    try {
      await copernicusApi.createJob(
        lakeId,
        startDate,
        endDate,
        status.request_key
      );
      setNotice(
        'Solicitud enviada. El worker descargará las escenas y calculará las estimaciones.'
      );
      await refresh({ withStatus: true });
      setPollsLeft(MAX_POLLS);
    } catch (error) {
      setSubmitError(
        describeCopernicusError(error, 'No se pudo solicitar la descarga.')
      );
      // Si falló la red, el trabajo pudo crearse igual: se conserva la misma clave
      // para que el reintento sea idempotente. Con una respuesta de la API, se renueva.
      const networkFailure = error instanceof ApiError && error.isNetworkError;
      await refresh({ withStatus: !networkFailure });
    } finally {
      if (mountedRef.current) setIsSubmitting(false);
    }
  };

  const hasActiveJob = jobs.some(isJobActive);
  const pollingStopped = hasActiveJob && pollsLeft === 0 && !isLoading;

  return (
    <section className="card" aria-labelledby="satellite-estimates-title">
      <div className="card-head">
        <h2 id="satellite-estimates-title">Estimaciones satelitales</h2>
        <span className={`badge ${status?.available ? 'validated' : 'draft'}`}>
          {status?.available ? 'Worker activo' : 'Worker inactivo'}
        </span>
      </div>
      <div className="card-body grid">
        <p className="lake-meta">
          El worker descarga recortes Sentinel-2 alrededor de cada estación
          activa y estima la clorofila-a con el modelo experimental{' '}
          <code>mlp-evaluado-127-v1</code>.
        </p>

        {isLoading && (
          <p className="card-note" role="status">
            Consultando el worker satelital...
          </p>
        )}
        {loadError && (
          <p className="status-banner danger" role="alert">
            {loadError}
          </p>
        )}

        {status && !status.available && (
          <p className="status-banner warning" role="status">
            El worker satelital no está activo en este servidor; por ahora no se
            pueden pedir descargas nuevas.
          </p>
        )}
        {status?.available && !(canWrite && status.can_request) && (
          <p className="card-note">
            Tu rol puede consultar resultados. Para pedir descargas se necesita
            rol de investigación, supervisión o administración.
          </p>
        )}

        {status?.available && canWrite && status.can_request && (
          <form
            className="grid grid-2"
            onSubmit={(event) => void submit(event)}
          >
            <div className="field">
              <label htmlFor="acquisition-start" className="label">
                Desde
              </label>
              <input
                id="acquisition-start"
                type="date"
                className="control"
                required
                min="2017-03-28"
                max={endDate || undefined}
                value={startDate}
                onChange={(event) => setStartDate(event.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="acquisition-end" className="label">
                Hasta
              </label>
              <input
                id="acquisition-end"
                type="date"
                className="control"
                required
                max={status.suggested_end_date}
                value={endDate}
                onChange={(event) => setEndDate(event.target.value)}
              />
            </div>
            <button
              type="submit"
              className="btn btn-primary"
              disabled={isSubmitting || hasActiveJob}
            >
              {isSubmitting ? 'Enviando...' : 'Solicitar estimaciones'}
            </button>
            <p className="card-note">
              Hasta {status.max_period_days} días,{' '}
              {status.max_scenes_per_station} escenas por estación y{' '}
              {status.max_jobs_per_account_per_day} solicitudes por día.
            </p>
          </form>
        )}

        {submitError && (
          <p className="status-banner danger" role="alert">
            {submitError}
          </p>
        )}
        {notice && (
          <p className="status-banner success" role="status">
            {notice}
          </p>
        )}
        {pollingStopped && (
          <p className="card-note" role="status">
            El trabajo sigue en curso.{' '}
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => setPollsLeft(MAX_POLLS)}
            >
              Actualizar
            </button>
          </p>
        )}

        {jobs.length > 0 && (
          <>
            <h3 className="label copernicus-caption">Solicitudes recientes</h3>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th scope="col">Período</th>
                    <th scope="col">Estado</th>
                    <th scope="col">Resultado</th>
                  </tr>
                </thead>
                <tbody>
                  {jobs.map((job) => {
                    const label = STATUS_LABELS[job.status] ?? {
                      text: job.status,
                      className: 'badge draft',
                    };
                    return (
                      <tr key={job.id}>
                        <td>
                          {formatDate(job.start_date)} –{' '}
                          {formatDate(job.end_date)}
                        </td>
                        <td>
                          <span className={label.className}>{label.text}</span>
                        </td>
                        <td className="card-note">{jobSummary(job)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </>
        )}

        {!isLoading && estimates.length === 0 && (
          <p className="card-note">
            Todavía no hay estimaciones satelitales para este lago.
          </p>
        )}
        {estimates.length > 0 && (
          <>
            <h3 className="label copernicus-caption">
              Clorofila-a estimada ({estimates.length})
            </h3>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th scope="col">Estación</th>
                    <th scope="col">Captura</th>
                    <th scope="col">Clorofila-a</th>
                  </tr>
                </thead>
                <tbody>
                  {estimates.map((estimate) => (
                    <tr key={estimate.id}>
                      <td>
                        <strong>{estimate.point_id}</strong>
                        {estimate.scene_id && (
                          <span
                            className="code-pill copernicus-scene__id"
                            title={estimate.scene_id}
                          >
                            {shortSceneId(estimate.scene_id)}
                          </span>
                        )}
                      </td>
                      <td>{formatDateTime(estimate.observed_at)}</td>
                      <td>
                        <strong>
                          {estimate.value.toFixed(2)} {estimate.unit}
                        </strong>
                        {estimate.outside_training_range && (
                          <span className="badge review no-dot copernicus-flag">
                            Fuera del rango de ajuste
                          </span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
        {estimates.length > 0 && (
          <p className="card-note">
            Predicción experimental: no es una medición de terreno ni acredita
            toxicidad o agua segura.
          </p>
        )}
      </div>
    </section>
  );
}
