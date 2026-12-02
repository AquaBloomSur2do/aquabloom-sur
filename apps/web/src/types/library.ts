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
