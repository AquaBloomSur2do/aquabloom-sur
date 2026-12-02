/** Vista satelital (Copernicus) y estimaciones Sentinel-2 del lago. */

export type PreviewKind = 'true_color' | 'ndci';

/** [oeste, sur, este, norte] en grados WGS84. */
export type LonLatBounds = [number, number, number, number];

export interface PreviewScene {
  scene_id: string;
  acquired_at: string;
  /** Nubosidad de toda la escena (%), no solo del lago. */
  cloud_cover: number | null;
}

export interface PreviewSceneList {
  lake_id: string;
  bounds: LonLatBounds;
  items: PreviewScene[];
  kinds: PreviewKind[];
  ndci_legend: Array<{ value: number; color: string }>;
  notice: string;
}

/** Imagen sobre el mapa del lago. */
export interface MapImageOverlay {
  url: string;
  bounds: LonLatBounds;
  opacity: number;
}

export interface AcquisitionStatus {
  available: boolean;
  can_request: boolean;
  reason: string | null;
  max_period_days: number;
  max_scenes_per_station: number;
  max_jobs_per_account_per_day: number;
  request_key: string;
  suggested_start_date: string;
  suggested_end_date: string;
}

export type AcquisitionJobStatus =
  'queued' | 'running' | 'succeeded' | 'failed';

export interface AcquisitionSummary {
  stations?: number;
  scenes_checked?: number;
  estimates_created?: number;
  quality_rejected?: number;
  already_available?: number;
  stations_without_scenes?: number;
}

export interface AcquisitionJob {
  id: string;
  lake_id: string;
  start_date: string;
  end_date: string;
  status: AcquisitionJobStatus | string;
  created_at: string;
  finished_at: string | null;
  error_code: string | null;
  summary: AcquisitionSummary | null;
}

export interface EstimatePoint {
  id: string;
  lake_id: string;
  point_id: string;
  latitude?: number | null;
  longitude?: number | null;
  value: number;
  unit: string;
  variable: string;
  observed_at: string;
  status: string;
  scene_id?: string | null;
  model_version?: string | null;
  warnings: string[];
  source?: 'satellite_acquisition' | null;
  outside_training_range?: boolean;
}

export interface EstimateList {
  items: EstimatePoint[];
  model_status: string;
  scope: string;
}
