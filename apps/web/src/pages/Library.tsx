import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react';
import { Link, useLocation, useParams, useSearchParams } from 'react-router-dom';
import { ApiError, apiClient } from '../services/apiClient';
import {
  LIBRARY_PAGE_SIZE,
  createResource,
  decideLibraryReviewRequest,
  fetchActiveLibraryLakes,
  getResource,
  listLibraryResourceVersions,
  listResources,
  reviewLibraryVersion,
  type LegacyLibraryVersion,
  type LibraryLakeOption,
  type LibraryReviewDecision,
} from '../services/library';
import {
  LIBRARY_RESOURCE_TYPE_LABELS,
  LIBRARY_STATUS_LABELS,
  LIBRARY_VISIBILITY_LABELS,
  type LibraryResourceInput,
  type LibraryResourceType,
  type LibraryVersion,
  type LibraryVisibility,
} from '../types/library';
import { PageState } from '../components/PageState';
import { useAuth } from '../contexts/useAuth';

/** Roles de "Autor de biblioteca" (ENDPOINTS_API.md, "Permisos que se repiten"). */
const AUTHOR_GLOBAL_ROLES = ['administrador', 'admin', 'investigador', 'supervisor'];
const AUTHOR_ORGANIZATION_ROLES = ['admin', 'member'];

interface OrganizationOption {
  id: string;
  name: string;
  role: string;
}

function getErrorMessage(error: unknown): string {
  return error instanceof Error ? error.message : 'No se pudo cargar la biblioteca.';
}

function formatBytes(size: number): string {
  return size < 1024 ? `${size} B` : `${(size / 1024).toFixed(1)} KiB`;
}

function ResourceAttribution({ version }: { version: LibraryVersion }) {
  return (
    <dl className="traceability-list">
      <div>
        <dt>Autor</dt>
        <dd>{version.author?.trim() ? version.author : 'Autor no declarado'}</dd>
      </div>
      <div>
        <dt>Licencia</dt>
        <dd>{version.license}</dd>
      </div>
      <div>
        <dt>Fuente</dt>
        <dd>
          <a href={version.source_url} target="_blank" rel="noreferrer">
            {version.source_url}
          </a>
        </dd>
      </div>
      <div>
        <dt>Atribución</dt>
        <dd>{version.attribution}</dd>
      </div>
    </dl>
  );
}

function ResourceFacts({
  version,
  lakeName,
}: {
  version: LibraryVersion;
  lakeName: string | undefined;
}) {
  return (
    <dl className="traceability-list">
      <div>
        <dt>Versión</dt>
        <dd>
          {version.number} · revisión {version.revision}
        </dd>
      </div>
      <div>
        <dt>Estado</dt>
        <dd>{LIBRARY_STATUS_LABELS[version.status] ?? version.status}</dd>
      </div>
      <div>
        <dt>Lago</dt>
        <dd>{lakeName ?? version.lake_id}</dd>
      </div>
      <div>
        <dt>Visibilidad</dt>
        <dd>{LIBRARY_VISIBILITY_LABELS[version.visibility] ?? version.visibility}</dd>
      </div>
      {version.file && (
        <div>
          <dt>Archivo</dt>
          <dd>
            {version.file.filename} ({formatBytes(version.file.size)}) · SHA-256{' '}
            <code>{version.file.checksum}</code>
          </dd>
        </div>
      )}
    </dl>
  );
}

// --- Revisión de versiones (forma anterior; la migran A2 y A4) -------------------------

const LEGACY_STATUS_LABELS: Record<LegacyLibraryVersion['status'], string> = {
  draft: 'Borrador',
  submitted: 'En revisión',
  approved: 'Aprobada',
  published: 'Publicada',
  withdrawn: 'Retirada',
  changes_requested: 'Cambios solicitados',
};

function resolveEffectiveVersionStatus(
  version: LegacyLibraryVersion,
): LegacyLibraryVersion['status'] {
  return version.review_request?.status === 'changes_requested'
    ? 'changes_requested'
    : version.status;
}

function ReviewWorkflowSection({
  version,
  onUpdated,
}: {
  version: LegacyLibraryVersion;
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
      <p>
        Estado actual: <strong>{LEGACY_STATUS_LABELS[effectiveStatus]}</strong>
      </p>
      {reviewRequest?.reason && (
        <p className="review-decision-reason">
          Motivo de decisión: <span>{reviewRequest.reason}</span>
        </p>
      )}
      {actionError && (
        <p className="field-error" role="alert">
          {actionError}
        </p>
      )}
      {canDecideReview && (
        <form onSubmit={(e) => void handleDecision(e)}>
          <div>
            <label htmlFor="review-decision-select">Decisión de revisión</label>
            <select
              id="review-decision-select"
              value={decision}
              onChange={(e) => setDecision(e.target.value as LibraryReviewDecision)}
            >
              <option value="approved">Aprobar</option>
              <option value="changes_requested">Solicitar cambios</option>
            </select>
          </div>
          <div>
            <label htmlFor="review-decision-reason">Motivo de la decisión</label>
            <textarea
              id="review-decision-reason"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            />
          </div>
          <button type="submit" className="btn btn-primary" disabled={isSubmitting}>
            Registrar decisión
          </button>
        </form>
      )}
    </section>
  );
}

// --- Alta de recursos ---------------------------------------------------------------

const EMPTY_FORM = {
  organization_id: '',
  title: '',
  author: '',
  resource_type: 'protocol' as LibraryResourceType,
  license: '',
  source_url: '',
  lake_id: '',
  visibility: 'private' as LibraryVisibility,
  description: '',
};

function describeCreateError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 403) {
      return 'No tienes permiso de autor de biblioteca en esa organización.';
    }
    if (error.status === 429) {
      return 'Hiciste demasiadas solicitudes seguidas. Espera un momento y vuelve a intentarlo.';
    }
    if (error.status === 422) {
      return 'Revisa los datos: la URL de procedencia debe ser http o https y los campos obligatorios no pueden ir vacíos.';
    }
  }
  return getErrorMessage(error);
}

function CreateResourceForm({
  organizations,
  lakes,
  onCreated,
}: {
  organizations: OrganizationOption[];
  lakes: LibraryLakeOption[];
  onCreated: (created: LibraryVersion) => void;
}) {
  const [form, setForm] = useState({
    ...EMPTY_FORM,
    organization_id: organizations[0]?.id ?? '',
  });
  const [isSaving, setIsSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  const update = (field: keyof typeof EMPTY_FORM, value: string) =>
    setForm((current) => ({ ...current, [field]: value }));

  const isComplete =
    form.organization_id !== '' &&
    form.title.trim() !== '' &&
    form.license.trim() !== '' &&
    form.source_url.trim() !== '' &&
    form.lake_id !== '';

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!isComplete) return;
    setIsSaving(true);
    setFormError(null);
    const input: LibraryResourceInput = {
      organization_id: form.organization_id,
      title: form.title.trim(),
      author: form.author.trim() || null,
      resource_type: form.resource_type,
      license: form.license.trim(),
      source_url: form.source_url.trim(),
      lake_id: form.lake_id,
      visibility: form.visibility,
      description: form.description.trim(),
    };
    try {
      const created = await createResource(input);
      setForm({ ...EMPTY_FORM, organization_id: form.organization_id });
      onCreated(created);
    } catch (error) {
      setFormError(describeCreateError(error));
    } finally {
      setIsSaving(false);
    }
  }

  return (
    <form
      className="card card-body library-create-form"
      aria-label="Registrar recurso"
      onSubmit={(event) => void handleSubmit(event)}
    >
      <h2>Registrar recurso</h2>
      <p className="card-note">
        Se crea con su versión 1 en borrador. Solo la ves tú y quienes revisan en tu
        organización hasta que se publique.
      </p>
      {formError && (
        <p className="status-banner danger" role="alert">
          {formError}
        </p>
      )}
      <div className="grid grid-2">
        <label className="label" htmlFor="library-new-organization">
          Organización
          <select
            id="library-new-organization"
            className="control"
            value={form.organization_id}
            onChange={(event) => update('organization_id', event.target.value)}
          >
            {organizations.map((organization) => (
              <option key={organization.id} value={organization.id}>
                {organization.name}
              </option>
            ))}
          </select>
        </label>
        <label className="label" htmlFor="library-new-lake">
          Lago
          <select
            id="library-new-lake"
            className="control"
            value={form.lake_id}
            onChange={(event) => update('lake_id', event.target.value)}
          >
            <option value="">Selecciona un lago</option>
            {lakes.map((lake) => (
              <option key={lake.id} value={lake.id}>
                {lake.name}
              </option>
            ))}
          </select>
        </label>
        <label className="label" htmlFor="library-new-title">
          Título
          <input
            id="library-new-title"
            className="control"
            maxLength={200}
            value={form.title}
            onChange={(event) => update('title', event.target.value)}
          />
        </label>
        <label className="label" htmlFor="library-new-author">
          Autor (opcional)
          <input
            id="library-new-author"
            className="control"
            maxLength={200}
            value={form.author}
            onChange={(event) => update('author', event.target.value)}
          />
        </label>
        <label className="label" htmlFor="library-new-type">
          Tipo
          <select
            id="library-new-type"
            className="control"
            value={form.resource_type}
            onChange={(event) => update('resource_type', event.target.value)}
          >
            {Object.entries(LIBRARY_RESOURCE_TYPE_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label className="label" htmlFor="library-new-visibility">
          Visibilidad al publicarse
          <select
            id="library-new-visibility"
            className="control"
            value={form.visibility}
            onChange={(event) => update('visibility', event.target.value)}
          >
            {Object.entries(LIBRARY_VISIBILITY_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label className="label" htmlFor="library-new-license">
          Licencia
          <input
            id="library-new-license"
            className="control"
            maxLength={200}
            placeholder="CC-BY-4.0"
            value={form.license}
            onChange={(event) => update('license', event.target.value)}
          />
        </label>
        <label className="label" htmlFor="library-new-source">
          URL de procedencia
          <input
            id="library-new-source"
            className="control"
            type="url"
            maxLength={2000}
            placeholder="https://"
            value={form.source_url}
            onChange={(event) => update('source_url', event.target.value)}
          />
        </label>
      </div>
      <label className="label" htmlFor="library-new-description">
        Descripción (opcional)
        <textarea
          id="library-new-description"
          className="control"
          maxLength={8000}
          value={form.description}
          onChange={(event) => update('description', event.target.value)}
        />
      </label>
      <button
        type="submit"
        className="btn btn-primary"
        disabled={!isComplete || isSaving}
      >
        {isSaving ? 'Registrando...' : 'Registrar recurso'}
      </button>
    </form>
  );
}

function useAuthorOrganizations(): OrganizationOption[] {
  const { user } = useAuth();
  const globalRole = String(user?.app_metadata?.role ?? '').trim().toLowerCase();
  const isAuthorRole = AUTHOR_GLOBAL_ROLES.includes(globalRole);
  const [organizations, setOrganizations] = useState<OrganizationOption[]>([]);

  useEffect(() => {
    if (!isAuthorRole) return;
    const controller = new AbortController();
    apiClient
      .get<OrganizationOption[]>('organizations/', { signal: controller.signal })
      .then((result) => {
        if (controller.signal.aborted || !Array.isArray(result)) return;
        setOrganizations(
          result.filter((organization) =>
            AUTHOR_ORGANIZATION_ROLES.includes(
              String(organization.role ?? '').trim().toLowerCase(),
            ),
          ),
        );
      })
      .catch(() => {
        // Sin organizaciones disponibles no se ofrece el alta; el listado sigue.
      });
    return () => controller.abort();
  }, [isAuthorRole]);

  return isAuthorRole ? organizations : [];
}

// --- Páginas ------------------------------------------------------------------------

export function LibraryPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const selectedLakeId = searchParams.get('lake_id') ?? '';
  const searchSuffix = selectedLakeId
    ? `?lake_id=${encodeURIComponent(selectedLakeId)}`
    : '';

  const [lakes, setLakes] = useState<LibraryLakeOption[]>([]);
  const [lakesError, setLakesError] = useState<string | null>(null);
  const [resources, setResources] = useState<LibraryVersion[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [isCreating, setIsCreating] = useState(false);
  const [createdMessage, setCreatedMessage] = useState<string | null>(null);
  const authorOrganizations = useAuthorOrganizations();

  const lakeNames = useMemo(
    () => new Map(lakes.map((lake) => [lake.id, lake.name])),
    [lakes],
  );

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
        const page = await listResources(
          LIBRARY_PAGE_SIZE,
          offset,
          selectedLakeId || undefined,
          signal,
        );
        if (!signal?.aborted) {
          setResources(page.items);
          setTotal(page.total);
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
    [offset, selectedLakeId],
  );

  useEffect(() => {
    const controller = new AbortController();
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void loadResources(controller.signal);
    return () => {
      controller.abort();
    };
  }, [loadResources, reloadKey]);

  const changeLakeFilter = (nextLakeId: string) => {
    const nextParams = new URLSearchParams(searchParams);
    if (nextLakeId) {
      nextParams.set('lake_id', nextLakeId);
    } else {
      nextParams.delete('lake_id');
    }
    setOffset(0);
    setSearchParams(nextParams);
  };

  const handleCreated = (created: LibraryVersion) => {
    setIsCreating(false);
    setCreatedMessage(`Recurso "${created.title}" registrado como borrador (versión 1).`);
    setOffset(0);
    setReloadKey((key) => key + 1);
  };

  const isForbidden = error instanceof ApiError && error.status === 403;
  const pageStart = total === 0 ? 0 : offset + 1;
  const pageEnd = Math.min(offset + resources.length, total);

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
        {authorOrganizations.length > 0 && (
          <button
            type="button"
            className="btn btn-primary"
            aria-expanded={isCreating}
            onClick={() => setIsCreating((open) => !open)}
          >
            {isCreating ? 'Cerrar formulario' : '+ Registrar recurso'}
          </button>
        )}
      </header>

      {createdMessage && (
        <p className="status-banner success" role="status">
          {createdMessage}
        </p>
      )}

      {isCreating && (
        <CreateResourceForm
          organizations={authorOrganizations}
          lakes={lakes}
          onCreated={handleCreated}
        />
      )}

      <section className="library-filters" aria-label="Filtros de biblioteca">
        <label htmlFor="library-lake-filter">Filtrar por lago</label>
        <select
          id="library-lake-filter"
          value={selectedLakeId}
          onChange={(event) => changeLakeFilter(event.target.value)}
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
            onClick={() => changeLakeFilter('')}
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
        <>
          <section className="library-grid" aria-label="Recursos de biblioteca">
            {resources.map((version) => (
              <article className="card library-card" key={version.resource_id}>
                <div>
                  <p className="eyebrow">
                    {LIBRARY_RESOURCE_TYPE_LABELS[version.resource_type] ??
                      version.resource_type}
                  </p>
                  <h2>
                    <Link
                      className="library-card__title"
                      to={`/library/${encodeURIComponent(version.resource_id)}${searchSuffix}`}
                    >
                      {version.title}
                    </Link>
                  </h2>
                </div>
                <ResourceAttribution version={version} />
                <footer className="library-card__footer">
                  <span>
                    {LIBRARY_VISIBILITY_LABELS[version.visibility] ?? version.visibility}
                  </span>
                  <span>{LIBRARY_STATUS_LABELS[version.status] ?? version.status}</span>
                  <span>Versión {version.number}</span>
                  <span>{lakeNames.get(version.lake_id) ?? 'Lago no disponible'}</span>
                </footer>
              </article>
            ))}
          </section>
          <nav className="library-pagination" aria-label="Paginación de recursos">
            <span>
              Mostrando {pageStart}–{pageEnd} de {total}
            </span>
            <button
              type="button"
              className="btn btn-secondary"
              disabled={offset === 0}
              onClick={() => setOffset(Math.max(0, offset - LIBRARY_PAGE_SIZE))}
            >
              Anterior
            </button>
            <button
              type="button"
              className="btn btn-secondary"
              disabled={offset + LIBRARY_PAGE_SIZE >= total}
              onClick={() => setOffset(offset + LIBRARY_PAGE_SIZE)}
            >
              Siguiente
            </button>
          </nav>
        </>
      )}
    </main>
  );
}

export function LibraryResourceDetail() {
  const { resourceId = '' } = useParams();
  const location = useLocation();
  const [resource, setResource] = useState<LibraryVersion | null>(null);
  const [lakeName, setLakeName] = useState<string | undefined>(undefined);
  const [versions, setVersions] = useState<LegacyLibraryVersion[]>([]);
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
      const nextResource = await getResource(resourceId);
      setResource(nextResource);
      fetchActiveLibraryLakes()
        .then((lakes) =>
          setLakeName(lakes.find((lake) => lake.id === nextResource.lake_id)?.name),
        )
        .catch(() => setLakeName(undefined));
      // El historial y la revisión usan las rutas de versiones (A2/A4); si todavía no
      // responden, la ficha del recurso se muestra igual.
      try {
        const nextVersions = await listLibraryResourceVersions(resourceId);
        setVersions(Array.isArray(nextVersions) ? nextVersions : []);
        setSelectedVersionId(nextVersions[0]?.id ?? '');
      } catch {
        setVersions([]);
      }
    } catch (loadError) {
      if (!(loadError instanceof ApiError && loadError.status === 404)) {
        setError(loadError);
      }
    } finally {
      setIsLoading(false);
    }
  }, [resourceId]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void loadResource();
  }, [loadResource, reloadKey]);

  const isForbidden = error instanceof ApiError && error.status === 403;
  const versionForReview =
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
          action={<Link to={`/library${location.search}`}>Volver a la biblioteca</Link>}
        />
      ) : resource === null ? (
        <PageState
          variant="empty"
          title="Recurso no disponible"
          message="El recurso no existe o no está visible para tu organización."
          action={<Link to={`/library${location.search}`}>Volver a la biblioteca</Link>}
        />
      ) : (
        <article className="card library-detail">
          <header className="page-head">
            <div>
              <p className="eyebrow">
                {LIBRARY_RESOURCE_TYPE_LABELS[resource.resource_type] ??
                  resource.resource_type}
              </p>
              <h1>{resource.title}</h1>
              <p className="library-dataset-note">
                Recurso de biblioteca · No pertenece al dataset oficial
              </p>
            </div>
            <Link to={`/library${location.search}`} className="btn btn-secondary">
              Volver a la biblioteca
            </Link>
          </header>
          {resource.description && <p>{resource.description}</p>}
          <ResourceAttribution version={resource} />
          <ResourceFacts version={resource} lakeName={lakeName} />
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
          {versionForReview ? (
            <ReviewWorkflowSection version={versionForReview} onUpdated={loadResource} />
          ) : null}
        </article>
      )}
    </main>
  );
}
