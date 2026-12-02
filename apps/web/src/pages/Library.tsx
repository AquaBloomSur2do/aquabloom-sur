import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react';
import { Link, useLocation, useParams, useSearchParams } from 'react-router-dom';
import { ApiError, apiClient, isMfaRequiredError } from '../services/apiClient';
import {
  LIBRARY_PAGE_SIZE,
  createResource,
  createVersion,
  deleteVersionFile,
  downloadVersionFile,
  fetchActiveLibraryLakes,
  getResource,
  listResources,
  listVersions,
  reviewLibraryVersion,
  updateVersion,
  uploadVersionFile,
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
  type LibraryVersionInput,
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

// --- Versiones: edición y versión nueva (A2) ------------------------------------------

/** Estados en los que la API permite editar la ficha (`PATCH .../versions/{id}`). */
const EDITABLE_VERSION_STATUSES: ReadonlyArray<LibraryVersion['status']> = [
  'draft',
  'rejected',
];

const VERSION_CONFLICT_NOTICE =
  'La versión cambió mientras la editabas. Cargamos su última revisión: revisa los datos y vuelve a guardar.';

function versionToFicha(version: LibraryVersion): LibraryVersionInput {
  return {
    title: version.title,
    author: version.author,
    resource_type: version.resource_type,
    license: version.license,
    source_url: version.source_url,
    lake_id: version.lake_id,
    visibility: version.visibility,
    description: version.description,
  };
}

function normalizeFicha(ficha: LibraryVersionInput): LibraryVersionInput {
  const author = ficha.author?.trim() ?? '';
  return {
    ...ficha,
    title: ficha.title.trim(),
    author: author === '' ? null : author,
    license: ficha.license.trim(),
    source_url: ficha.source_url.trim(),
    description: ficha.description?.trim() ?? '',
  };
}

function describeVersionError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 400) {
      return 'El lago de la versión ya no está disponible.';
    }
    if (error.status === 403) {
      return 'Solo el propietario con permiso de autor puede cambiar las versiones de este recurso.';
    }
    if (error.status === 409) {
      return 'No se pudo completar: la versión no admite cambios o se alcanzó el límite de versiones.';
    }
    if (error.status === 422) {
      return 'Revisa los datos: la URL de procedencia debe ser http o https y los campos obligatorios no pueden ir vacíos.';
    }
    if (error.status === 429) {
      return 'Hiciste demasiadas solicitudes seguidas. Espera un momento y vuelve a intentarlo.';
    }
  }
  return getErrorMessage(error);
}

/**
 * Ficha editable de una versión en `draft` o `rejected`. Se envía con la revisión que se
 * está viendo (`expected_revision`); si la API responde 409, se recarga la versión.
 * El padre la monta con `key={id:revision}`, así el formulario parte de la última ficha.
 */
function VersionEditor({
  resourceId,
  version,
  onChanged,
}: {
  resourceId: string;
  version: LibraryVersion;
  onChanged: (versionId: string, notice: string) => Promise<void>;
}) {
  const [form, setForm] = useState<LibraryVersionInput>(() => versionToFicha(version));
  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function update<K extends keyof LibraryVersionInput>(
    field: K,
    value: LibraryVersionInput[K],
  ) {
    setForm((current) => ({ ...current, [field]: value }));
  }

  async function handleSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setIsSaving(true);
    setError(null);
    try {
      const updated = await updateVersion(
        resourceId,
        version.id,
        normalizeFicha(form),
        version.revision,
      );
      await onChanged(updated.id, 'Cambios guardados.');
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        await onChanged(version.id, VERSION_CONFLICT_NOTICE);
        return;
      }
      setError(describeVersionError(err));
    } finally {
      setIsSaving(false);
    }
  }

  return (
    <form
      aria-label="Editar ficha de la versión"
      className="library-version-editor"
      onSubmit={(e) => void handleSubmit(e)}
    >
      <h2>Editar ficha</h2>
      {error && (
        <p className="field-error" role="alert">
          {error}
        </p>
      )}
      <div>
        <label htmlFor="version-edit-title">Título</label>
        <input
          id="version-edit-title"
          required
          maxLength={200}
          value={form.title}
          onChange={(e) => update('title', e.target.value)}
        />
      </div>
      <div>
        <label htmlFor="version-edit-author">Autor</label>
        <input
          id="version-edit-author"
          maxLength={200}
          value={form.author ?? ''}
          onChange={(e) => update('author', e.target.value)}
        />
      </div>
      <div>
        <label htmlFor="version-edit-license">Licencia</label>
        <input
          id="version-edit-license"
          required
          maxLength={200}
          value={form.license}
          onChange={(e) => update('license', e.target.value)}
        />
      </div>
      <div>
        <label htmlFor="version-edit-source">URL de procedencia</label>
        <input
          id="version-edit-source"
          type="url"
          required
          maxLength={2000}
          value={form.source_url}
          onChange={(e) => update('source_url', e.target.value)}
        />
      </div>
      <div>
        <label htmlFor="version-edit-visibility">Visibilidad</label>
        <select
          id="version-edit-visibility"
          value={form.visibility ?? 'private'}
          onChange={(e) => update('visibility', e.target.value as LibraryVisibility)}
        >
          {(Object.keys(LIBRARY_VISIBILITY_LABELS) as LibraryVisibility[]).map((value) => (
            <option key={value} value={value}>
              {LIBRARY_VISIBILITY_LABELS[value]}
            </option>
          ))}
        </select>
      </div>
      <div>
        <label htmlFor="version-edit-description">Descripción</label>
        <textarea
          id="version-edit-description"
          maxLength={8000}
          value={form.description ?? ''}
          onChange={(e) => update('description', e.target.value)}
        />
      </div>
      <button type="submit" className="btn btn-primary" disabled={isSaving}>
        Guardar cambios
      </button>
    </form>
  );
}

// --- Archivo de la versión (A3) --------------------------------------------------------

/** Mismo límite que la API: `.md` o `.txt` UTF-8 de 1 byte a 1 MiB. */
const MAX_VERSION_FILE_BYTES = 1024 * 1024;
const VERSION_FILE_EXTENSIONS = ['.md', '.txt'];

/** Mensaje cuando la API exige MFA reciente (DELETE del archivo en producción). */
const FILE_MFA_MESSAGE =
  'Borrar el archivo requiere una sesión con verificación en dos pasos, que la web todavía no soporta.';

function describeFileError(error: unknown): string {
  if (isMfaRequiredError(error)) return FILE_MFA_MESSAGE;
  if (error instanceof ApiError) {
    if (error.status === 413) return 'El archivo supera el máximo de 1 MiB.';
    if (error.status === 415) return 'Solo se aceptan archivos .md o .txt en texto UTF-8.';
    if (error.status === 400) {
      return 'El archivo no es válido: usa un nombre .md o .txt y texto en UTF-8.';
    }
  }
  return describeVersionError(error);
}

function saveTextAsFile(filename: string, text: string) {
  const url = URL.createObjectURL(new Blob([text], { type: 'text/plain;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

/**
 * Archivo de la versión: cualquiera que vea la versión puede descargarlo; el
 * propietario lo sube o lo quita mientras la versión está en `draft` o `rejected`.
 * Cada cambio usa la revisión vigente; ante un 409 se recarga la versión.
 */
function VersionFileSection({
  resourceId,
  version,
  canEdit,
  onChanged,
}: {
  resourceId: string;
  version: LibraryVersion;
  canEdit: boolean;
  onChanged: (versionId: string, notice: string) => Promise<void>;
}) {
  const [isBusy, setIsBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function run(action: () => Promise<string>) {
    setIsBusy(true);
    setError(null);
    try {
      await onChanged(version.id, await action());
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        await onChanged(version.id, VERSION_CONFLICT_NOTICE);
        return;
      }
      setError(describeFileError(err));
    } finally {
      setIsBusy(false);
    }
  }

  async function handleUpload(file: File | undefined) {
    if (!file) return;
    const name = file.name.toLowerCase();
    if (!VERSION_FILE_EXTENSIONS.some((extension) => name.endsWith(extension))) {
      setError('Solo se aceptan archivos .md o .txt.');
      return;
    }
    if (file.size === 0 || file.size > MAX_VERSION_FILE_BYTES) {
      setError('El archivo debe tener entre 1 byte y 1 MiB.');
      return;
    }
    const text = await file.text();
    await run(async () => {
      await uploadVersionFile(resourceId, version.id, file.name, version.revision, text);
      return `Archivo ${file.name} cargado.`;
    });
  }

  async function handleDownload() {
    if (!version.file) return;
    setError(null);
    try {
      saveTextAsFile(
        version.file.filename,
        await downloadVersionFile(resourceId, version.id),
      );
    } catch (err) {
      setError(describeFileError(err));
    }
  }

  async function handleDelete() {
    await run(async () => {
      await deleteVersionFile(resourceId, version.id, version.revision);
      return 'Archivo eliminado.';
    });
  }

  if (!version.file && !canEdit) return null;

  return (
    <section aria-label="Archivo de la versión" className="library-version-file">
      <h2>Archivo</h2>
      {error && (
        <p className="field-error" role="alert">
          {error}
        </p>
      )}
      {version.file ? (
        <p>
          {version.file.filename} ({formatBytes(version.file.size)}){' '}
          <button
            type="button"
            className="btn btn-secondary"
            disabled={isBusy}
            onClick={() => void handleDownload()}
          >
            Descargar archivo
          </button>
          {canEdit && (
            <button
              type="button"
              className="btn btn-secondary"
              disabled={isBusy}
              onClick={() => void handleDelete()}
            >
              Quitar archivo
            </button>
          )}
        </p>
      ) : (
        <p>La versión no tiene archivo adjunto.</p>
      )}
      {canEdit && (
        <div>
          <label htmlFor="version-file-input">
            {version.file ? 'Reemplazar archivo (.md o .txt)' : 'Subir archivo (.md o .txt)'}
          </label>
          <input
            id="version-file-input"
            type="file"
            accept=".md,.txt,text/markdown,text/plain"
            disabled={isBusy}
            onChange={(event) => {
              const input = event.currentTarget;
              void handleUpload(input.files?.[0]).finally(() => {
                input.value = '';
              });
            }}
          />
        </div>
      )}
    </section>
  );
}

// --- Revisión de versiones (la decisión la migra A4) ----------------------------------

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

  const canDecideReview = version.status === 'in_review';

  async function handleDecision(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!canDecideReview) return;
    if (reason.trim() === '') {
      setActionError('Debes ingresar un motivo para registrar la decisión.');
      return;
    }
    setIsSubmitting(true);
    setActionError(null);
    try {
      await reviewLibraryVersion(version.id, { decision, reason });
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
        Estado actual:{' '}
        <strong>{LIBRARY_STATUS_LABELS[version.status] ?? version.status}</strong>
      </p>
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
  const { user } = useAuth();
  const [resource, setResource] = useState<LibraryVersion | null>(null);
  const [lakeName, setLakeName] = useState<string | undefined>(undefined);
  const [versions, setVersions] = useState<LibraryVersion[]>([]);
  const [selectedVersionId, setSelectedVersionId] = useState('');
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [notice, setNotice] = useState<string | null>(null);
  const [versionError, setVersionError] = useState<string | null>(null);
  const [isCreatingVersion, setIsCreatingVersion] = useState(false);

  /** Recarga las versiones visibles y deja seleccionada `preferredId` si sigue visible. */
  const loadVersions = useCallback(
    async (preferredId?: string) => {
      // El historial usa `GET .../versions`; si falla, la ficha del recurso se muestra igual.
      try {
        const page = await listVersions(resourceId);
        const items = Array.isArray(page?.items) ? page.items : [];
        setVersions(items);
        setSelectedVersionId(
          items.find((version) => version.id === preferredId)?.id ?? items[0]?.id ?? '',
        );
      } catch {
        setVersions([]);
        setSelectedVersionId('');
      }
    },
    [resourceId],
  );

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
      await loadVersions(nextResource.selected_version_id);
    } catch (loadError) {
      if (!(loadError instanceof ApiError && loadError.status === 404)) {
        setError(loadError);
      }
    } finally {
      setIsLoading(false);
    }
  }, [resourceId, loadVersions]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void loadResource();
  }, [loadResource, reloadKey]);

  const isForbidden = error instanceof ApiError && error.status === 403;
  const selectedVersion =
    versions.find((version) => version.id === selectedVersionId) ?? null;
  const isOwner = Boolean(user?.id) && resource?.owner_id === user?.id;
  const canEditSelected =
    isOwner &&
    selectedVersion !== null &&
    EDITABLE_VERSION_STATUSES.includes(selectedVersion.status);

  async function handleVersionChanged(versionId: string, message: string) {
    setVersionError(null);
    setNotice(message);
    await loadVersions(versionId);
  }

  async function handleCreateVersion() {
    if (!selectedVersion) return;
    setIsCreatingVersion(true);
    setVersionError(null);
    setNotice(null);
    try {
      const created = await createVersion(
        resourceId,
        normalizeFicha(versionToFicha(selectedVersion)),
      );
      await handleVersionChanged(
        created.id,
        `Se creó la versión ${created.number} como borrador.`,
      );
    } catch (err) {
      setVersionError(describeVersionError(err));
    } finally {
      setIsCreatingVersion(false);
    }
  }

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
          {notice && (
            <p className="library-notice" role="status">
              {notice}
            </p>
          )}
          {versionError && (
            <p className="field-error" role="alert">
              {versionError}
            </p>
          )}
          {versions.length > 0 && (
            <div className="library-version-selector">
              <label htmlFor="library-version-select">Seleccionar versión</label>
              <select
                id="library-version-select"
                value={selectedVersionId}
                onChange={(event) => {
                  setNotice(null);
                  setSelectedVersionId(event.target.value);
                }}
              >
                {versions.map((version) => (
                  <option key={version.id} value={version.id}>
                    {`Versión ${version.number} · ${
                      LIBRARY_STATUS_LABELS[version.status] ?? version.status
                    }`}
                  </option>
                ))}
              </select>
              {isOwner && selectedVersion && (
                <button
                  type="button"
                  className="btn btn-secondary"
                  disabled={isCreatingVersion}
                  onClick={() => void handleCreateVersion()}
                >
                  Crear versión nueva
                </button>
              )}
            </div>
          )}
          {selectedVersion && canEditSelected && (
            <VersionEditor
              key={`${selectedVersion.id}:${selectedVersion.revision}`}
              resourceId={resourceId}
              version={selectedVersion}
              onChanged={handleVersionChanged}
            />
          )}
          {selectedVersion && (
            <VersionFileSection
              key={`file:${selectedVersion.id}:${selectedVersion.revision}`}
              resourceId={resourceId}
              version={selectedVersion}
              canEdit={canEditSelected}
              onChanged={handleVersionChanged}
            />
          )}
          {selectedVersion ? (
            <ReviewWorkflowSection version={selectedVersion} onUpdated={loadResource} />
          ) : null}
        </article>
      )}
    </main>
  );
}
