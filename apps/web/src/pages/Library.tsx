import { useCallback, useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { ApiError } from '../services/apiClient';
import {
  getLibraryResource,
  listLibraryResourceVersions,
  listLibraryResources,
  type LibraryResource,
  type LibraryVersion,
} from '../services/library';
import { PageState } from '../components/PageState';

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
  return (
    <dl className="traceability-list">
      <div>
        <dt>Versión</dt>
        <dd>{version?.version ?? 'Sin versión disponible'}</dd>
      </div>
      <div>
        <dt>Estado</dt>
        <dd>{version?.status ?? 'Sin versión'}</dd>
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
        setSelectedVersionId(nextVersions[0]?.id ?? '');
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
    versions.find((version) => version.id === selectedVersionId) ?? null;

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
          {versions.length > 0 ? (
            <div className="library-version-selector">
              <label htmlFor="library-version-select">
                Seleccionar versión
              </label>
              <select
                id="library-version-select"
                value={selectedVersionId}
                onChange={(event) => setSelectedVersionId(event.target.value)}
              >
                {versions.map((version) => (
                  <option key={version.id} value={version.id}>
                    {version.version} · {version.status}
                  </option>
                ))}
              </select>
            </div>
          ) : (
            <p className="subtitle">Este recurso no tiene versiones.</p>
          )}
          <p className="library-dataset-note">
            Recurso de biblioteca · No pertenece al dataset oficial
          </p>
          <ResourceAttribution version={selectedVersion} />
          <ResourceFacts resource={resource} version={selectedVersion} />
        </article>
      )}
    </main>
  );
}
