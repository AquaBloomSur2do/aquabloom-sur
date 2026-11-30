import type { JobStatusResponse, PilotReport } from './executions';
import {
  formatCount,
  formatScientificMeasurement,
  MISSING_UNIT_LABEL,
  resolvePrecision,
  resolveUnit,
} from './scientificMeasurement';

const MISSING_LINK_LABEL = 'Enlace no informado';

function formatCleanText(value: unknown, fallback = 'No informado'): string {
  if (typeof value !== 'string') return fallback;
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : fallback;
}

function formatLinkOrMissing(urlOrRef: unknown): string {
  if (typeof urlOrRef !== 'string') return MISSING_LINK_LABEL;
  const trimmed = urlOrRef.trim();
  if (!trimmed) return MISSING_LINK_LABEL;
  if (/^https?:\/\//i.test(trimmed)) {
    return `[${trimmed}](${trimmed})`;
  }
  return trimmed;
}

function formatReference(value: unknown): string {
  if (typeof value !== 'string' || !value.trim()) return 'No informada';
  return formatLinkOrMissing(value);
}

function formatNumberWithUnit(
  value: unknown,
  unit: string | null,
  precision: number | null
): string {
  return formatScientificMeasurement(value, { unit, precision }).label;
}

export function buildPilotReportFilename(job: JobStatusResponse): string {
  const safeId = (job.job_id || 'informe-piloto').replace(/[^a-zA-Z0-9_-]/g, '_');
  return `informe-piloto-${safeId}.md`;
}

export function buildPilotReportMarkdown(
  job: JobStatusResponse,
  reportOverride?: PilotReport | null
): string {
  const report = reportOverride ?? job.result?.pilot_report ?? null;
  if (!report) {
    return '';
  }

  const unit = resolveUnit(report.results.unit, job.result?.unit);
  // Misma precisión que la ficha web para que la vista y el .md coincidan.
  const precision = resolvePrecision(job.result?.precision);
  const predictions = Array.isArray(report.results.predictions)
    ? report.results.predictions
        .map((pred, idx) => `  - Muestra ${idx + 1}: ${formatNumberWithUnit(pred, unit, precision)}`)
        .join('\n')
    : `  - ${MISSING_LINK_LABEL}`;

  const limitations =
    Array.isArray(report.limitations) && report.limitations.length > 0
      ? report.limitations.map((item) => `- ${item.trim()}`).join('\n')
      : `- ${MISSING_LINK_LABEL}`;

  const provenanceSources = job.result?.provenance?.sources ?? [];
  const sourcesList =
    provenanceSources.length > 0
      ? provenanceSources
          .map(
            (source) =>
              `- **ID:** ${formatCleanText(source.id)} — **Referencia:** ${formatReference(source.source_name)} — **SHA-256:** ${formatCleanText(source.checksum)}`
          )
          .join('\n')
      : report.provenance.manifest.sources.length > 0
        ? report.provenance.manifest.sources
            .map((source) => `- **Referencia:** ${formatReference(source)}`)
            .join('\n')
        : `- ${MISSING_LINK_LABEL}`;
  const sceneReference =
    job.scene_id ?? job.result?.provenance?.pilot_fixture?.scene_identifier;

  const lines: string[] = [
    '# Informe Piloto',
    '',
    `- **ID de ejecución (execution_job_id):** ${formatCleanText(job.job_id)}`,
    `- **Estado del trabajo:** ${formatCleanText(job.status)}`,
    '',
    '## Método',
    '',
    `- **Modelo:** ${formatCleanText(report.method.model)}`,
    `- **Estrategia:** ${formatCleanText(report.method.strategy)}`,
    `- **Variable objetivo:** ${formatCleanText(report.method.target_variable)}`,
    `- **Partición:** ${formatCleanText(report.method.split_strategy)} (ratio ${report.method.split_ratio})`,
    `- **Versión de código:** ${formatCleanText(report.method.code_version)}`,
    `- **Entorno:** ${formatCleanText(report.method.environment)}`,
    '',
    '## Resultados',
    '',
    `- **Valor de predicción:** ${formatNumberWithUnit(report.results.prediction_value, unit, precision)}`,
    `- **Unidad:** ${unit ?? MISSING_UNIT_LABEL}`,
    `- **MAE:** ${formatNumberWithUnit(report.results.metrics.mae, unit, precision)}`,
    `- **RMSE:** ${formatNumberWithUnit(report.results.metrics.rmse, unit, precision)}`,
    `- **Muestras de entrenamiento:** ${formatCount(report.results.train_sample_count).text}`,
    `- **Muestras de validación:** ${formatCount(report.results.validation_sample_count).text}`,
    '- **Predicciones individuales:**',
    predictions,
    '',
    '## Limitaciones',
    '',
    limitations,
    '',
    '## Procedencia',
    '',
    `- **ID de dataset:** ${formatCleanText(report.provenance.dataset_id, MISSING_LINK_LABEL)}`,
    `- **ID de versión de dataset:** ${formatCleanText(report.provenance.dataset_version_id, MISSING_LINK_LABEL)}`,
    `- **ID de versión de modelo:** ${formatCleanText(report.provenance.model_version_id, MISSING_LINK_LABEL)}`,
    `- **ID / referencia de escena:** ${formatCleanText(sceneReference, 'No informada')}`,
    `- **Checksum del manifiesto:** ${formatCleanText(report.provenance.manifest.manifest_checksum, MISSING_LINK_LABEL)}`,
    '- **Fuentes:**',
    sourcesList,
    `- **Enlace / ruta de manifiesto:** ${formatLinkOrMissing(report.provenance.manifest.storage_path)}`,
  ];

  return `${lines.join('\n')}\n`;
}
