import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { Link, useLocation, useParams, useSearchParams } from 'react-router-dom';
import { ApiError } from '../services/apiClient';
import {
  fetchActiveLibraryLakes,
  getLibraryResource,
  listLibraryResourceVersions,
  listLibraryResources,
  decideLibraryReviewRequest,
  reviewLibraryVersion,
  type LibraryLakeOption,
  type LibraryResource,
  type LibraryReviewDecision,
  type LibraryVersion,
} from '../services/library';
import { PageState } from '../components/PageState';

const VERSION_STATUS_LABELS: Record<LibraryVersion['status'], string> = {
  draft: 'Borrador',
  submitted: 'En revisión',
  approved: 'Aprobada',
  published: 'Publicada',
  withdrawn: 'Retirada',
  changes_requested: 'Cambios solicitados',
};

function resolveEffectiveVersionStatus(version: LibraryVersion): LibraryVersion['status'] {
  return version.review_request?.status === 'changes_requested'
    ? 'changes_requested'
    : version.status;
}

function getErrorMessage(error: unknown): string {
  return error instanceof Error
    ? error.message
    : 'No se pudo cargar la biblioteca.';
}

function ResourceAttribution({
  version,
}: {
  version: LibraryVersion | null | undefined;
}) {
  const author = version?.author;
  const authorName =
    author?.status === 'known' && author.name?.trim()
      ? author.name
      : 'Autor desconocido';
  const license = version?.license;
  const source = version?.source;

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
      {author?.orcid && (
        <div>
          <dt>ORCID</dt>
          <dd>{author.orcid}</dd>
        </div>
      )}
      <div>
        <dt>Fuente</dt>
        <dd>
          {source?.url ? (
            <a href={source.url} target="_blank" rel="noreferrer">
              {source.name}
            </a>
          ) : (
            source?.name ?? 'Sin fuente declarada'
          )}
        </dd>
      </div>
    </dl>
  );
}

function ResourceFacts({
  resource,
  version,
}: {
  resource: LibraryResource;
  version: LibraryVersion | null;
}) {
  const effectiveStatus = version ? resolveEffectiveVersionStatus(version) : null;
  return (
    <dl className="traceability-list">
      <div>
        <dt>Versión</dt>
        <dd>{version?.version ?? 'Sin versión disponible'}</dd>
      </div>
      <div>
        <dt>Estado</dt>
        <dd>{effectiveStatus ? VERSION_STATUS_LABELS[effectiveStatus] : 'Sin versión'}</dd>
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
  const effectiveStatus = resolveEffectiveVersionStatus(version);
  const canDecideReview =
    version.status === 'submitted' ||
    (reviewRequest?.status === 'submitted' && Boolean(reviewRequest.id));

  async function handleDecision(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!reviewRequest?.id && version.status !== 'submitted') return;
    if (reason.trim() === '') {
      setActionError('Debes ingresar un motivo para registrar la decisión.');
      return;
    }
    setIsSubmitting(true);
    setActionError(null);
    try {
      if (reviewRequest?.id) {
        await decideLibraryReviewRequest(reviewRequest.id, { decision, reason });
      } else {
        await reviewLibraryVersion(version.id, { decision, reason });
      }
      setReason('');
      await onUpdated();
    } catch (err) {
      setActionError(getErrorMessage(err));
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <section aria-label="Flujo de revisión" className="library-review-workflow">
      <h2>Revisión de versión</h2>
      <p>Estado actual: <strong>{VERSION_STATUS_LABELS[effectiveStatus]}</strong></p>
      {reviewRequest?.reason && (
        <p className="review-decision-reason">Motivo de decisión: <span>{reviewRequest.reason}</span></p>
      )}
      {actionError && <p className="field-error" role="alert">{actionError}</p>}
      {canDecideReview && (
        <form onSubmit={(e) => void handleDecision(e)}>
          <div>
            <label htmlFor="review-decision-select">Decisión de revisión</label>
            <select id="review-decision-select" value={decision} onChange={(e) => setDecision(e.target.value as LibraryReviewDecision)}>
              <option value="approved">Aprobar</option>
              <option value="changes_requested">Solicitar cambios</option>
            </select>
          </div>
          <div>
            <label htmlFor="review-decision-reason">Motivo de la decisión</label>
            <textarea id="review-decision-reason" value={reason} onChange={(e) => setReason(e.target.value)} />
          </div>
          <button type="submit" className="btn btn-primary" disabled={isSubmitting}>Registrar decisión</button>
        </form>
      )}
    </section>
  );
}

export function LibraryPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const selectedLakeId = searchParams.get('lake_id') ?? '';
  const searchSuffix = selectedLakeId
    ? `?lake_id=${encodeURIComponent(selectedLakeId)}`
    : '';

  const [lakes, setLakes] = useState<LibraryLakeOption[]>([]);
  const [lakesError, setLakesError] = useState<string | null>(null);
  const [resources, setResources] = useState<LibraryResource[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    fetchActiveLibraryLakes(controller.signal)
      .then((activeLakes) => {
        if (!controller.signal.aborted) {
          setLakesError(null);
          setLakes(activeLakes);
        }
      })
      .catch((loadError) => {
        if (!controller.signal.aborted) {
          setLakesError(getErrorMessage(loadError));
        }
      });

    return () => {
      controller.abort();
    };
  }, []);

  const loadResources = useCallback(
    async (signal?: AbortSignal) => {
      setIsLoading(true);
      setError(null);
      try {
        const items = await listLibraryResources({
          lakeId: selectedLakeId || undefined,
          signal,
        });
        if (!signal?.aborted) {
          setResources(items);
        }
      } catch (loadError) {
        if (!signal?.aborted) {
          setError(loadError);
        }
      } finally {
        if (!signal?.aborted) {
          setIsLoading(false);
        }
      }
    },
    [selectedLakeId]
  );

  useEffect(() => {
    const controller = new AbortController();
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void loadResources(controller.signal);
    return () => {
      controller.abort();
    };
  }, [loadResources, reloadKey]);

  const handleLakeChange = (nextLakeId: string) => {
    const nextParams = new URLSearchParams(searchParams);
    if (nextLakeId) {
      nextParams.set('lake_id', nextLakeId);
    } else {
      nextParams.delete('lake_id');
    }
    setSearchParams(nextParams);
  };

  const handleClearFilter = () => {
    const nextParams = new URLSearchParams(searchParams);
    nextParams.delete('lake_id');
    setSearchParams(nextParams);
  };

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

      <section className="library-filters" aria-label="Filtros de biblioteca">
        <label htmlFor="library-lake-filter">Filtrar por lago</label>
        <select
          id="library-lake-filter"
          value={selectedLakeId}
          onChange={(event) => handleLakeChange(event.target.value)}
        >
          <option value="">Todos los lagos</option>
          {lakes.map((lake) => (
            <option key={lake.id} value={lake.id}>
              {lake.name}
            </option>
          ))}
        </select>
        {selectedLakeId && (
          <button
            type="button"
            className="btn btn-secondary"
            onClick={handleClearFilter}
          >
            Limpiar filtro
          </button>
        )}
        {lakesError && (
          <p className="field-error" role="alert">
            {lakesError}
          </p>
        )}
      </section>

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
          message={
            selectedLakeId
              ? 'No hay recursos visibles para el lago seleccionado.'
              : 'No hay recursos visibles para mostrar.'
          }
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
                    to={`/library/${resource.id}${searchSuffix}`}
                  >
                    {resource.title}
                  </Link>
                </h2>
              </div>
              <ResourceAttribution version={resource.version} />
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
  const location = useLocation();
  const [resource, setResource] = useState<LibraryResource | null>(null);
  const [versions, setVersions] = useState<LibraryVersion[]>([]);
  const [selectedVersionId, setSelectedVersionId] = useState('');
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [reloadKey, setReloadKey] = useState(0);

  const loadResource = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    setResource(null);
    setVersions([]);
    setSelectedVersionId('');
    try {
      const nextResource = await getLibraryResource(resourceId);
      setResource(nextResource);
      if (nextResource) {
        const nextVersions = await listLibraryResourceVersions(resourceId);
        setVersions(nextVersions);
        setSelectedVersionId(
          nextVersions[0]?.id ?? nextResource.version?.id ?? ''
        );
      }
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
  const selectedVersion =
    versions.find((version) => version.id === selectedVersionId) ??
    resource?.version ??
    null;
  const versionForReview =
    resource?.version && resource.version.id === selectedVersion?.id
      ? resource.version
      : selectedVersion;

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
          action={
            <Link to={`/library${location.search}`}>Volver a la biblioteca</Link>
          }
        />
      ) : resource === null ? (
        <PageState
          variant="empty"
          title="Recurso no disponible"
          message="El recurso no existe o no está visible para tu organización."
          action={
            <Link to={`/library${location.search}`}>Volver a la biblioteca</Link>
          }
        />
      ) : (
        <article className="card library-detail">
          <header className="page-head">
            <div>
              <p className="eyebrow">{resource.resource_type}</p>
              <h1>{resource.title}</h1>
              <p className="library-dataset-note">
                Recurso de biblioteca · No pertenece al dataset oficial
              </p>
            </div>
            <Link
              to={`/library${location.search}`}
              className="btn btn-secondary"
            >
              Volver a la biblioteca
            </Link>
          </header>
          {versions.length > 0 && (
            <div className="library-version-selector">
              <label htmlFor="library-version-select">Seleccionar versión</label>
              <select
                id="library-version-select"
                value={selectedVersionId}
                onChange={(event) => setSelectedVersionId(event.target.value)}
              >
                {versions.map((version) => (
                  <option key={version.id} value={version.id}>
                    {version.version}
                  </option>
                ))}
              </select>
            </div>
          )}
          <ResourceAttribution version={selectedVersion} />
          <ResourceFacts resource={resource} version={selectedVersion} />
          {versionForReview ? (
            <ReviewWorkflowSection
              version={versionForReview}
              onUpdated={loadResource}
            />
          ) : null}
        </article>
      )}
    </main>
  );
}
