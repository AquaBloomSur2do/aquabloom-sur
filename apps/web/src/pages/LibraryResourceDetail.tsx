import { Link, useLocation, useParams } from 'react-router-dom';
import type { LibraryResource } from '../services/library';

function isLibraryResource(value: unknown): value is LibraryResource {
  return (
    typeof value === 'object' &&
    value !== null &&
    'id' in value &&
    typeof value.id === 'string' &&
    'title' in value &&
    typeof value.title === 'string' &&
    'resource_type' in value &&
    typeof value.resource_type === 'string'
  );
}

export function LibraryResourceDetail() {
  const { resourceId } = useParams();
  const location = useLocation();
  const state = location.state;
  const resource =
    typeof state === 'object' &&
    state !== null &&
    'resource' in state &&
    isLibraryResource(state.resource)
      ? state.resource
      : null;
  const listPath = `/library${location.search}`;

  return (
    <section className="library-resource-detail">
      <Link to={listPath} className="btn btn-secondary">
        Volver al listado
      </Link>
      {resource && resource.id === resourceId ? (
        <article className="card">
          <h1>{resource.title}</h1>
          <p>{resource.resource_type}</p>
        </article>
      ) : (
        <div className="page-state page-state--error" role="alert">
          <p>No se pudo recuperar el recurso desde esta navegación.</p>
        </div>
      )}
    </section>
  );
}
