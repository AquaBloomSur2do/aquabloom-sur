import type {
  JobStatusResponse,
  PointPredictionItem,
} from '../services/executions';

/**
 * Adaptador móvil de referencia (S3-62 / AQU-400).
 *
 * No existe aplicación móvil en el repositorio: este módulo modela cómo un
 * cliente móvil debe interpretar `JobStatus` siguiendo únicamente el contrato
 * documentado en `docs/mobile-client-examples.md` (§3.2 y §3.4) y
 * `docs/pilot-estimation-guide.md`. Solo se usa en pruebas para contrastarlo
 * con lo que renderiza la vista web real (`ScientificJobDetail`). No replica
 * etiquetas ni formato visual de la web.
 */

export interface MobileProvenance {
  modelName: string | null;
  modelVersionId: string | null;
  trainingJobId: string | null;
  datasetId: string | null;
  datasetVersionId: string | null;
  sceneId: string | null;
}

export interface MobilePoint {
  label: string | null;
  value: number | null;
  unit: string | null;
}

export interface MobileEstimationView {
  identifier: string;
  status: JobStatusResponse['status'];
  provenance: MobileProvenance;
  points: MobilePoint[];
  originFlags: Record<'is_synthetic' | 'dataset_is_synthetic' | 'scene_is_synthetic', boolean | null>;
  warnings: string[];
}

function text(value: unknown): string | null {
  if (typeof value !== 'string') return null;
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : null;
}

function firstText(...values: unknown[]): string | null {
  for (const value of values) {
    const candidate = text(value);
    if (candidate) return candidate;
  }
  return null;
}

function finite(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

function flag(value: unknown): boolean | null {
  return typeof value === 'boolean' ? value : null;
}

function pointItems(result: Record<string, unknown>): PointPredictionItem[] {
  const source = Array.isArray(result.predictions)
    ? result.predictions
    : Array.isArray(result.points)
      ? result.points
      : [];
  return source.filter(
    (item): item is PointPredictionItem =>
      typeof item === 'object' && item !== null
  );
}

export function interpretAsMobile(job: JobStatusResponse): MobileEstimationView {
  const result = (job.result ?? {}) as Record<string, unknown>;
  const config = job.config ?? {};
  const artifact = (result.model_artifact ?? null) as { job_id?: unknown } | null;
  const rootUnit = text(result.unit);

  return {
    // §3.2: el identificador estable es `job_id`.
    identifier: job.job_id,
    // §3.2: `status` del JobStatus es la fuente de verdad (result.status se ignora).
    status: job.status,
    provenance: {
      modelName: firstText(result.model_name, result.model, config.model_name),
      // §3.1: `config.model_id` se registra como `model_version_id`.
      modelVersionId: firstText(
        job.model_version_id,
        config.model_id,
        result.model_id,
        result.model_version_id
      ),
      trainingJobId: firstText(
        result.training_job_id,
        artifact?.job_id,
        config.training_job_id
      ),
      datasetId: firstText(result.dataset_id, config.dataset_id),
      datasetVersionId: firstText(
        result.dataset_version_id,
        job.dataset_version_id,
        config.dataset_version_id,
        config.version_id
      ),
      // §3.2: `scene_id` llega en la raíz y en `config`.
      sceneId: firstText(job.scene_id, config.scene_id),
    },
    // Guía piloto: `unit` raíz aplica a los puntos que no declaran la suya.
    points: pointItems(result).map((point) => ({
      label: firstText(point.station_name, point.station_code, point.point_id),
      value: finite(point.predicted_value) ?? finite(point.value),
      unit: text(point.unit) ?? rootUnit,
    })),
    originFlags: {
      is_synthetic: flag(result.is_synthetic),
      dataset_is_synthetic: flag(result.dataset_is_synthetic),
      scene_is_synthetic: flag(result.scene_is_synthetic),
    },
    warnings: Array.isArray(result.warnings)
      ? result.warnings
          .map((warning) => text(warning))
          .filter((warning): warning is string => warning !== null)
      : [],
  };
}
