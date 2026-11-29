import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { Link, useParams } from 'react-router-dom';
import { ApiError } from '../services/apiClient';
import {
  decideLibraryReviewRequest,
  getLibraryResource,
  listLibraryResources,
  submitLibraryVersionForReview,
  type LibraryResource,
  type LibraryReviewDecision,
  type LibraryVersion,
} from '../services/library';
import { PageState } from '../components/PageState';

const VERSION_STATUS_LABELS: Record<LibraryVersion['status'], string> = {
  draft: 'Borrador',
  submitted: 'En revisión',
  approved: 'Aprobada',
  changes_requested: 'Cambios solicitados',
  published: 'Publicada',
  withdrawn: 'Retirada',
};

function getErrorMessage(error: unknown): string {
  return error instanceof Error
    ? error.message
    : 'No se pudo cargar la biblioteca.';
}

function ResourceAttribution({ resource }: { resource: LibraryResource }) {
  const author = resource.version?.author;
  const authorName =
    author?.status === 'known' && author.name?.trim()
      ? author.name
      : 'Autor desconocido';
  const license = resource.version?.license;

  return (
    <dl className="traceability-list">
      <div>
        <dt>Autor</dt>
        <dd>{authorName}</dd>
      </div>
      <div>
        <dt>Licencia</dt>
        <dd>
          {license ? (
            license.url ? (
              <a href={license.url} target="_blank" rel="noreferrer">
                {license.spdx_id}
              </a>
            ) : (
              license.spdx_id
            )
          ) : (
            'Sin licencia declarada'
          )}
        </dd>
      </div>
    </dl>
  );
}

function ResourceFacts({ resource }: { resource: LibraryResource }) {
  const versionStatus = resource.version?.status;

  return (
    <dl className="traceability-list">
      <div>
        <dt>Versión</dt>
        <dd>{resource.version?.version ?? 'Sin versión disponible'}</dd>
      </div>
      <div>
        <dt>Estado</dt>
        <dd>
          {versionStatus ? VERSION_STATUS_LABELS[versionStatus] : 'Sin versión'}
        </dd>
      </div>
      <div>
        <dt>Lago</dt>
        <dd>{resource.lake_id ?? 'Sin lago asociado'}</dd>
      </div>
      <div>
        <dt>Visibilidad</dt>
        <dd>{resource.visibility === 'public' ? 'Público' : 'Privado'}</dd>
      </div>
    </dl>
  );
}

function ReviewWorkflowSection({
  version,
  onUpdated,
}: {
  version: LibraryVersion;
  onUpdated: () => Promise<void>;
}) {
  const [decision, setDecision] = useState<LibraryReviewDecision>('approved');
  const [reason, setReason] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const reviewRequest = version.review_request ?? null;
  const canSubmitForReview =
    version.status === 'draft' &&
    (!reviewRequest ||
      reviewRequest.status === 'changes_requested');
  const canDecideReview =
    reviewRequest?.status === 'submitted' && Boolean(reviewRequest.id);
  const currentStatus = reviewRequest?.status ?? version.status;

  async function handleSubmitForReview() {
    setIsSubmitting(true);
    setActionError(null);
    try {
      await submitLibraryVersionForReview(version.id);
      await onUpdated();
    } catch (submitError) {
      setActionError(getErrorMessage(submitError));
    } finally {
      setIsSubmitting(false);
    }
  }

  async function handleDecisionSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!reviewRequest?.id) {
      return;
    }

    setIsSubmitting(true);
    setActionError(null);
    try {
      await decideLibraryReviewRequest(reviewRequest.id, { decision, reason });
      setReason('');
      await onUpdated();
    } catch (decisionError) {
      setActionError(getErrorMessage(decisionError));
    } finally {
      setIsSubmitting(false);
    }
  }

  function handleDecisionChange(value: string) {
    if (value === 'approved' || value === 'changes_requested') {
      setDecision(value);
    }
  }

  return (
    <section className="library-review" aria-label="Revisión de versión">
      <h2>Revisión</h2>
      <p>
        Estado actual:{' '}
        <strong>{VERSION_STATUS_LABELS[currentStatus]}</strong>
      </p>

      {reviewRequest?.reason ? (
        <p>
          Motivo de la decisión: <span>{reviewRequest.reason}</span>
        </p>
      ) : null}

      {actionError ? <p role="alert">{actionError}</p> : null}

      {canSubmitForReview ? (
        <button
          type="button"
          className="btn btn-primary"
          disabled={isSubmitting}
          onClick={() => void handleSubmitForReview()}
        >
          {isSubmitting ? 'Enviando...' : 'Enviar versión a revisión'}
        </button>
      ) : null}

      {canDecideReview ? (
        <form onSubmit={(event) => void handleDecisionSubmit(event)}>
          <div>
            <label htmlFor="review-decision">Decisión de revisión</label>
            <select
              id="review-decision"
              value={decision}
              disabled={isSubmitting}
              onChange={(event) => handleDecisionChange(event.target.value)}
            >
              <option value="approved">Aprobar versión</option>
              <option value="changes_requested">Solicitar cambios</option>
            </select>
          </div>
          <div>
            <label htmlFor="review-reason">Motivo de la decisión</label>
            <textarea
              id="review-reason"
              value={reason}
              disabled={isSubmitting}
              onChange={(event) => setReason(event.target.value)}
              rows={3}
              required
            />
          </div>
          <button
            type="submit"
            className="btn btn-primary"
            disabled={isSubmitting}
          >
            {isSubmitting ? 'Registrando...' : 'Registrar decisión'}
          </button>
        </form>
      ) : null}
    </section>
  );
}

export function LibraryPage() {
  const [resources, setResources] = useState<LibraryResource[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [reloadKey, setReloadKey] = useState(0);

  const loadResources = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      setResources(await listLibraryResources());
    } catch (loadError) {
      setError(loadError);
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void loadResources();
  }, [loadResources, reloadKey]);

  const isForbidden = error instanceof ApiError && error.status === 403;

  return (
    <main className="content-container library-page">
      <header className="page-head">
        <div>
          <p className="eyebrow">Biblioteca científica</p>
          <h1>Recursos</h1>
          <p className="subtitle">
            Explora recursos científicos visibles para tu organización.
          </p>
        </div>
      </header>

      {isLoading ? (
        <PageState variant="loading" message="Cargando recursos..." />
      ) : error ? (
        <PageState
          variant={isForbidden ? 'forbidden' : 'error'}
          title={isForbidden ? 'Acceso denegado' : undefined}
          message={
            isForbidden
              ? 'No tienes una membresía activa para consultar esta biblioteca.'
              : getErrorMessage(error)
          }
          onRetry={() => setReloadKey((key) => key + 1)}
        />
      ) : resources.length === 0 ? (
        <PageState
          variant="empty"
          title="Biblioteca vacía"
          message="No hay recursos visibles para mostrar."
        />
      ) : (
        <section className="library-grid" aria-label="Recursos de biblioteca">
          {resources.map((resource) => (
            <article className="card library-card" key={resource.id}>
              <div>
                <p className="eyebrow">{resource.resource_type}</p>
                <h2>
                  <Link
                    className="library-card__title"
                    to={`/library/${resource.id}`}
                  >
                    {resource.title}
                  </Link>
                </h2>
              </div>
              <ResourceAttribution resource={resource} />
              <footer className="library-card__footer">
                <span>
                  {resource.visibility === 'public' ? 'Público' : 'Privado'}
                </span>
                <span>{resource.version?.version ?? 'Sin versión'}</span>
              </footer>
            </article>
          ))}
        </section>
      )}
    </main>
  );
}

export function LibraryResourceDetail() {
  const { resourceId = '' } = useParams();
  const [resource, setResource] = useState<LibraryResource | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [reloadKey, setReloadKey] = useState(0);

  const loadResource = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      setResource(await getLibraryResource(resourceId));
    } catch (loadError) {
      setError(loadError);
    } finally {
      setIsLoading(false);
    }
  }, [resourceId]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void loadResource();
  }, [loadResource, reloadKey]);

  const isForbidden = error instanceof ApiError && error.status === 403;

  return (
    <main className="content-container library-page">
      <p className="eyebrow">Biblioteca científica</p>
      {isLoading ? (
        <PageState variant="loading" message="Cargando recurso..." />
      ) : error ? (
        <PageState
          variant={isForbidden ? 'forbidden' : 'error'}
          title={isForbidden ? 'Acceso denegado' : undefined}
          message={
            isForbidden
              ? 'No tienes una membresía activa para consultar este recurso.'
              : getErrorMessage(error)
          }
          onRetry={() => setReloadKey((key) => key + 1)}
          action={<Link to="/library">Volver a la biblioteca</Link>}
        />
      ) : resource === null ? (
        <PageState
          variant="empty"
          title="Recurso no disponible"
          message="El recurso no existe o no está visible para tu organización."
          action={<Link to="/library">Volver a la biblioteca</Link>}
        />
      ) : (
        <article className="card library-detail">
          <header className="page-head">
            <div>
              <p className="eyebrow">{resource.resource_type}</p>
              <h1>{resource.title}</h1>
            </div>
            <Link to="/library" className="btn btn-secondary">
              Volver a la biblioteca
            </Link>
          </header>
          <ResourceAttribution resource={resource} />
          <ResourceFacts resource={resource} />
          {resource.version ? (
            <ReviewWorkflowSection
              version={resource.version}
              onUpdated={loadResource}
            />
          ) : null}
        </article>
      )}
    </main>
  );
}
