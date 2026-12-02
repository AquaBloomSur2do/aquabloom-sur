// apps/web/src/types/satellite.ts

/**
 * Representa el estado de procesamiento o calidad de una escena satelital
 */
export type SceneQuality = 'VALID' | 'CLOUDY' | 'INVALID' | 'PROCESSING';

/**
 * Representa una escena satelital (S2A/S2B L2A) persistida en el sistema
 */
export interface SatelliteScene {
  id: string;
  lake_id: string;
  scene_identifier: string;
  acquisition_date: string;          // Fecha de captura (ISO 8601 UTC)
  // `GET /api/v1/scenes` (SceneOut) no trae estos campos: son opcionales.
  cloud_cover_percentage?: number | null;
  quality_status?: SceneQuality;
  metadata?: Record<string, unknown>;
  file_references?: Record<string, unknown>[];
  created_at: string;
}

/**
 * Esquema de respuesta paginada al listar escenas en el catálogo
 */
export interface SceneListResponse {
  items: SatelliteScene[];
  total: number;
  page: number;
  page_size: number;
}
