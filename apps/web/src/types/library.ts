// Tipos de biblioteca según ENDPOINTS_API.md (ResourceInput, VersionOutput,
// ResourceListOutput y FileOutput). En toda la biblioteca, `id` identifica la VERSIÓN
// y `resource_id` identifica el RECURSO.

export type LibraryResourceType = 'article' | 'report' | 'protocol' | 'data_reference';

export type LibraryVisibility = 'private' | 'organization' | 'public';

export type LibraryVersionStatus =
  | 'draft'
  | 'in_review'
  | 'approved'
  | 'rejected'
  | 'published';

/** Metadatos del archivo de una versión (`FileOutput`). */
export interface LibraryFile {
  filename: string;
  content_type: string;
  checksum: string;
  size: number;
}

/** Una versión de un recurso (`VersionOutput`). */
export interface LibraryVersion {
  /** Versión. */
  id: string;
  /** Recurso al que pertenece la versión. */
  resource_id: string;
  title: string;
  author: string | null;
  resource_type: LibraryResourceType;
  license: string;
  source_url: string;
  lake_id: string;
  visibility: LibraryVisibility;
  description: string;
  number: number;
  revision: number;
  status: LibraryVersionStatus;
  organization_id: string;
  owner_id: string;
  selected_version_id: string;
  published_version_id: string | null;
  is_official_dataset: boolean;
  attribution: string;
  created_by: string;
  created_at: string;
  published_by: string | null;
  published_at: string | null;
  file: LibraryFile | null;
}

/** Alta de un recurso y su primera versión en borrador (`ResourceInput`). */
export interface LibraryResourceInput {
  title: string;
  author?: string | null;
  resource_type: LibraryResourceType;
  license: string;
  source_url: string;
  lake_id: string;
  visibility?: LibraryVisibility;
  description?: string;
  organization_id: string;
}

/** Ficha de una versión nueva de un recurso existente (`VersionInput`). */
export type LibraryVersionInput = Omit<LibraryResourceInput, 'organization_id'>;

/** Edición de la ficha con control de concurrencia (`VersionEdit`). */
export interface LibraryVersionEdit extends LibraryVersionInput {
  expected_revision: number;
}

/** Versiones visibles de un recurso, sin paginación (`VersionListOutput`). */
export interface LibraryVersionList {
  items: LibraryVersion[];
}

/** Listado paginado de recursos visibles (`ResourceListOutput`). */
export interface LibraryResourceList {
  items: LibraryVersion[];
  total: number;
  limit: number;
  offset: number;
}

export const LIBRARY_RESOURCE_TYPE_LABELS: Record<LibraryResourceType, string> = {
  article: 'Artículo',
  report: 'Informe',
  protocol: 'Protocolo',
  data_reference: 'Referencia de datos',
};

export const LIBRARY_VISIBILITY_LABELS: Record<LibraryVisibility, string> = {
  private: 'Privado',
  organization: 'Organización',
  public: 'Público',
};

export const LIBRARY_STATUS_LABELS: Record<LibraryVersionStatus, string> = {
  draft: 'Borrador',
  in_review: 'En revisión',
  approved: 'Aprobada',
  rejected: 'Rechazada',
  published: 'Publicada',
};

export type LibraryReviewStatus = 'pending' | 'approved' | 'rejected' | 'withdrawn';

/** Decisión de un revisor (`ReviewDecision.decision`). */
export type LibraryReviewDecisionValue = 'approved' | 'rejected';

/** Revisión de una versión (`ReviewOutput`). */
export interface LibraryReview {
  id: string;
  version_id: string;
  /** Revisión de la versión que se envió a revisar. */
  version_revision: number;
  requested_by: string;
  requested_at: string;
  status: LibraryReviewStatus;
  decided_by: string | null;
  decided_at: string | null;
  reason: string | null;
}

/** Revisiones de una versión (`ReviewListOutput`). */
export interface LibraryReviewList {
  items: LibraryReview[];
}

/** Cuerpo de la decisión (`ReviewDecision`). */
export interface LibraryReviewDecisionInput {
  expected_revision: number;
  decision: LibraryReviewDecisionValue;
  reason: string;
}

export const LIBRARY_REVIEW_STATUS_LABELS: Record<LibraryReviewStatus, string> = {
  pending: 'Pendiente',
  approved: 'Aprobada',
  rejected: 'Rechazada',
  withdrawn: 'Retirada',
};

/** Evento registrado en `library.audit` (`AuditEventOutput`). */
export interface LibraryAuditEvent {
  id: string;
  organization_id: string;
  resource_id: string;
  version_id: string | null;
  actor_id: string;
  correlation_id: string;
  action: string;
  created_at: string;
}

/** Listado de eventos de auditoría de un recurso (`AuditListOutput`). */
export interface LibraryAuditList {
  items: LibraryAuditEvent[];
}

/** Reporte sobre una versión publicada (`ResourceReportOutput`). */
export interface LibraryResourceReport {
  id: string;
  version_id: string;
  reported_by: string;
  reason: string;
  status: 'open' | 'resolved';
  resolved_by: string | null;
  resolution: string | null;
  created_at: string;
  resolved_at: string | null;
}

/** Listado de reportes de un recurso (`ResourceReportListOutput`). */
export interface LibraryResourceReportList {
  items: LibraryResourceReport[];
}
