import {
  MISSING_REFERENCE_LABEL,
  formatPilotReference,
} from '../services/pilotReports';
import type { SavedPilotReport } from '../services/pilotReports';
import {
  buildPilotReferenceIndexFromSavedReport,
  downloadPilotReferenceIndex,
} from '../services/pilotReferenceIndex';

export interface PilotReportPanelProps {
  report: SavedPilotReport | null;
  loading: boolean;
  error: string | null;
  onRetry?: () => void;
  onClose?: () => void;
}

function formatReportNumber(value: number | null | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) {
    return MISSING_REFERENCE_LABEL;
  }
  return Number.isInteger(value) ? String(value) : value.toFixed(4);
}

function formatReportDate(value: string | null | undefined): string {
  if (!value || !value.trim()) {
    return MISSING_REFERENCE_LABEL;
  }
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString();
}

export function PilotReportPanel({
  report,
  loading,
  error,
  onRetry,
  onClose,
}: PilotReportPanelProps) {
  const handleDownloadReferenceIndex = (format: 'json' | 'markdown') => {
    if (!report) return;
    const referenceIndex = buildPilotReferenceIndexFromSavedReport(report);
    downloadPilotReferenceIndex(referenceIndex, format);
  };

  return (
    <section
      className="card detail-full"
      aria-labelledby="pilot-report-panel-heading"
    >
      <div className="card-head">
        <div>
          <h2 id="pilot-report-panel-heading">
            {report?.title?.trim() || 'Informe piloto'}
          </h2>
          {report?.report_id && (
            <p className="card-note">
              Identificador del informe:{' '}
              <span className="code-pill">{report.report_id}</span>
            </p>
          )}
        </div>
        <div
          style={{
            display: 'flex',
            gap: '0.5rem',
            flexWrap: 'wrap',
            alignItems: 'center',
          }}
        >
          {report && (
            <>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => handleDownloadReferenceIndex('json')}
              >
                Descargar índice (.json)
              </button>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => handleDownloadReferenceIndex('markdown')}
              >
                Descargar índice (.md)
              </button>
            </>
          )}
          {onClose && (
            <button
              type="button"
              className="btn btn-secondary"
              onClick={onClose}
            >
              Cerrar informe
            </button>
          )}
        </div>
      </div>

      <div className="card-body grid">
        {loading ? (
          <p role="status">Cargando informe piloto...</p>
        ) : error ? (
          <div className="status-banner danger detail-full" role="alert">
            <p>{error}</p>
            {onRetry && (
              <button
                type="button"
                className="btn btn-secondary"
                onClick={onRetry}
              >
                Reintentar
              </button>
            )}
          </div>
        ) : !report ? (
          <p className="card-note" role="status">
            No se encontró un informe piloto guardado para este trabajo.
          </p>
        ) : (
          <>
            <div className="detail">
              <span>Trabajo científico asociado</span>
              <span className="code-pill">
                {formatPilotReference(
                  report.report.provenance.execution_job_id,
                  report.job_id,
                )}
              </span>
            </div>

            <div className="detail">
              <span>Fecha de emisión</span>
              <b>
                {formatReportDate(
                  report.report.generated_at || report.created_at,
                )}
              </b>
            </div>

            <h3 className="detail-full">Método</h3>
            <div className="detail">
              <span>Modelo</span>
              <b>{formatPilotReference(report.report.method.model)}</b>
            </div>
            <div className="detail">
              <span>Estrategia</span>
              <b>{formatPilotReference(report.report.method.strategy)}</b>
            </div>
            <div className="detail">
              <span>Variable objetivo</span>
              <b>
                {formatPilotReference(report.report.method.target_variable)}
              </b>
            </div>
            <div className="detail">
              <span>Partición</span>
              <b>
                {formatPilotReference(report.report.method.split_strategy)} (
                {formatReportNumber(report.report.method.split_ratio)})
              </b>
            </div>
            <div className="detail">
              <span>Versión de código / Entorno</span>
              <b>
                {formatPilotReference(report.report.method.code_version)} ·{' '}
                {formatPilotReference(report.report.method.environment)}
              </b>
            </div>

            <h3 className="detail-full">Resultados</h3>
            <div className="detail">
              <span>Predicción de referencia</span>
              <b>
                {formatReportNumber(report.report.results.prediction_value)}{' '}
                {formatPilotReference(report.report.results.unit)}
              </b>
            </div>
            <div className="detail">
              <span>MAE</span>
              <b>{formatReportNumber(report.report.results.metrics?.mae)}</b>
            </div>
            <div className="detail">
              <span>RMSE</span>
              <b>{formatReportNumber(report.report.results.metrics?.rmse)}</b>
            </div>
            <div className="detail">
              <span>Muestras (entrenamiento / validación)</span>
              <b>
                {formatReportNumber(report.report.results.train_sample_count)} /{' '}
                {formatReportNumber(
                  report.report.results.validation_sample_count,
                )}
              </b>
            </div>

            <h3 className="detail-full">Procedencia y referencias</h3>
            <div className="detail">
              <span>Dataset</span>
              <b>
                {formatPilotReference(report.report.provenance.dataset_id)}
              </b>
            </div>
            <div className="detail">
              <span>Versión del dataset</span>
              <b>
                {formatPilotReference(
                  report.report.provenance.dataset_version_id,
                  report.dataset_version_id,
                )}
              </b>
            </div>
            <div className="detail">
              <span>Escena (scene_id)</span>
              <b>{formatPilotReference(report.report.provenance.scene_id)}</b>
            </div>
            <div className="detail">
              <span>Identificador de escena</span>
              <b>
                {formatPilotReference(
                  report.report.provenance.scene_identifier,
                )}
              </b>
            </div>
            <div className="detail">
              <span>Versión del modelo (model_version_id)</span>
              <b>
                {formatPilotReference(
                  report.report.provenance.model_version_id,
                  report.model_version_id,
                )}
              </b>
            </div>
            <div className="detail">
              <span>Checksum del manifiesto</span>
              <span className="code-pill">
                {formatPilotReference(
                  report.report.provenance.manifest?.manifest_checksum,
                )}
              </span>
            </div>
            <div className="detail">
              <span>Ruta del manifiesto</span>
              <b>
                {formatPilotReference(
                  report.report.provenance.manifest?.storage_path,
                )}
              </b>
            </div>

            <div className="detail detail-full">
              <span>Fuentes del manifiesto</span>
              {Array.isArray(report.report.provenance.manifest?.sources) &&
              report.report.provenance.manifest.sources.length > 0 ? (
                <ul className="traceability-list">
                  {report.report.provenance.manifest.sources.map((source) => (
                    <li key={source.id}>
                      {source.name} ({source.id}) —{' '}
                      <span className="code-pill">{source.checksum}</span>
                    </li>
                  ))}
                </ul>
              ) : (
                <b>{MISSING_REFERENCE_LABEL}</b>
              )}
            </div>

            <h3 className="detail-full">Limitaciones científicas</h3>
            <div className="detail detail-full">
              {Array.isArray(report.report.limitations) &&
              report.report.limitations.length > 0 ? (
                <ul className="traceability-list">
                  {report.report.limitations.map((limitation) => (
                    <li key={limitation}>{limitation}</li>
                  ))}
                </ul>
              ) : (
                <b>{MISSING_REFERENCE_LABEL}</b>
              )}
            </div>
          </>
        )}
      </div>
    </section>
  );
}
