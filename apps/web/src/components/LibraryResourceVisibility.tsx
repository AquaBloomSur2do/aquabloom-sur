import type { LibraryResource } from '../types/library';

interface LibraryResourceProps {
  resource: LibraryResource;
}

interface LibraryResourceCardProps extends LibraryResourceProps {
  onOpen?: (resource: LibraryResource) => void;
}

interface LibraryResourceSheetProps extends LibraryResourceProps {
  onClose?: () => void;
}

function normalizeValue(value: string | null | undefined): string {
  return value?.trim().toLowerCase() ?? '';
}

function getVisibilityBadge(visibility: LibraryResource['visibility']) {
  switch (normalizeValue(visibility)) {
    case 'public':
      return { label: 'Público', className: 'public' };
    case 'private':
      return { label: 'Privado', className: 'restricted' };
    default:
      return { label: 'Visibilidad no informada', className: 'restricted' };
  }
}

function getStatusBadge(status: LibraryResource['status']) {
  switch (normalizeValue(status)) {
    case 'draft':
      return { label: 'Borrador', className: 'draft' };
    case 'submitted':
      return { label: 'En revisión', className: 'review' };
    case 'approved':
      return { label: 'Aprobada', className: 'validated' };
    case 'published':
      return { label: 'Publicada', className: 'validated' };
    case 'withdrawn':
      return { label: 'Retirada', className: 'reported' };
    default:
      return { label: 'Estado no informado', className: 'draft' };
  }
}

function ResourceBadges({ resource }: LibraryResourceProps) {
  const visibility = getVisibilityBadge(resource.visibility);
  const status = getStatusBadge(resource.status);

  return (
    <div className="library-resource-badges" aria-label="Visibilidad y estado">
      <span className={`badge ${visibility.className}`}>{visibility.label}</span>
      <span className={`badge ${status.className}`}>{status.label}</span>
    </div>
  );
}

export function LibraryResourceCard({
  resource,
  onOpen,
}: LibraryResourceCardProps) {
  return (
    <article className="card library-resource-card">
      <div>
        <h3>{resource.title}</h3>
        <p>{resource.resource_type}</p>
        <ResourceBadges resource={resource} />
      </div>
      {onOpen && (
        <button
          type="button"
          className="btn btn-secondary"
          aria-label={`Ver ficha de ${resource.title}`}
          onClick={() => onOpen(resource)}
        >
          Ver ficha
        </button>
      )}
    </article>
  );
}

export function LibraryResourceSheet({
  resource,
  onClose,
}: LibraryResourceSheetProps) {
  const headingId = `library-resource-sheet-${resource.id}`;

  return (
    <article
      className="card library-resource-sheet"
      aria-labelledby={headingId}
    >
      <header className="card-head">
        <div>
          <h2 id={headingId}>{resource.title}</h2>
          <p>{resource.resource_type}</p>
        </div>
        {onClose && (
          <button
            type="button"
            className="btn btn-secondary"
            aria-label={`Cerrar ficha de ${resource.title}`}
            onClick={onClose}
          >
            Cerrar
          </button>
        )}
      </header>
      <div className="card-body">
        <h3>Visibilidad y estado</h3>
        <ResourceBadges resource={resource} />
      </div>
    </article>
  );
}
