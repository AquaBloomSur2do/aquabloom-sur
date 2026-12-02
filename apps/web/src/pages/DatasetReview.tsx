import { useCallback, useEffect, useMemo, useState } from 'react';
import { AddScenesPanel } from '../components/datasets/AddScenesPanel';
import { SceneReviewTable } from '../components/datasets/SceneReviewTable';
import { TrainingDataPanel } from '../components/datasets/TrainingDataPanel';
import { TrainingFilePanel } from '../components/datasets/TrainingFilePanel';
import { VersionLifecycle } from '../components/datasets/VersionLifecycle';
import {
  STATE_LABELS,
  latestDecision,
  type ReviewSummary,
} from '../components/datasets/datasetHelpers';
import { useAuth } from '../contexts/useAuth';
import { apiClient } from '../services/apiClient';
import {
  DATASET_APPROVAL_ROLES,
  SAMPLE_WRITER_ROLES,
  describeDatasetError,
  isContentLocked,
  datasetsApi,
  normalizeState,
} from '../services/datasets';
import type {
  DatasetReviewResponse,
  DatasetVersion,
  DatasetVersionState,
  ReviewDataset,
} from '../types/dataset';
import './DatasetReview.css';

interface OrganizationSummary {
  id: string;
  name: string;
  role: string;
}

type VersionTab = 'scenes' | 'add' | 'training-data' | 'training-file';

const STATE_BADGES: Record<DatasetVersionState, string> = {
  DRAFT: 'draft',
  IN_REVIEW: 'review',
  APPROVED: 'review',
  PUBLISHED: 'validated',
  ARCHIVED: 'restricted',
};

const versionState = (version: DatasetVersion): DatasetVersionState =>
  normalizeState(version.state ?? version.status);

const summarize = (version: DatasetVersion | undefined): ReviewSummary => {
  const summary: ReviewSummary = { total: 0, undecided: 0, accepted: 0, rejected: 0 };
  for (const membership of version?.memberships ?? []) {
    summary.total += 1;
    const decision = latestDecision(membership);
    if (!decision) summary.undecided += 1;
    else if (decision.decision === 'accepted') summary.accepted += 1;
    else summary.rejected += 1;
  }
  return summary;
};

const formatDate = (value: string | null | undefined): string => {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleDateString('es-CL', { day: '2-digit', month: 'short', year: 'numeric' });
};

export function DatasetReview() {
  const { user } = useAuth();
  const [review, setReview] = useState<DatasetReviewResponse | null>(null);
  const [organizations, setOrganizations] = useState<OrganizationSummary[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [datasetId, setDatasetId] = useState('');
  const [versionId, setVersionId] = useState('');
  const [tab, setTab] = useState<VersionTab>('scenes');
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [reviewResult, organizationList] = await Promise.all([
        datasetsApi.review(),
        apiClient.get<OrganizationSummary[]>('organizations/').catch(() => []),
      ]);
      if (!reviewResult || !Array.isArray(reviewResult.items)) {
        throw new Error('La respuesta de datasets no tiene un formato válido.');
      }
      setReview(reviewResult);
      setOrganizations(organizationList);
      setLoadError(null);
      // Conserva la selección si sigue existiendo; si no, el primer dataset.
      setDatasetId((current) =>
        reviewResult.items.some((dataset) => dataset.id === current)
          ? current
          : (reviewResult.items[0]?.id ?? ''),
      );
    } catch (error) {
      setLoadError(describeDatasetError(error, 'No se pudieron cargar los datasets.'));
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [load]);

  const datasets = useMemo(() => review?.items ?? [], [review]);
  const dataset: ReviewDataset | undefined = datasets.find((item) => item.id === datasetId);
  const versions = useMemo(
    () => [...(dataset?.versions ?? [])].sort((a, b) => b.version_number - a.version_number),
    [dataset],
  );
  const version = versions.find((item) => item.id === versionId) ?? versions[0];
  const state = version ? versionState(version) : 'DRAFT';
  const summary = summarize(version);
  const organization = organizations.find((org) => org.id === dataset?.organization_id);
  const orgRole = organization?.role.trim().toLowerCase() ?? '';
  const canApprove = DATASET_APPROVAL_ROLES.includes(orgRole);
  const globalRole = String(user?.app_metadata?.role ?? '').toLowerCase();
  const canWriteTrainingData = SAMPLE_WRITER_ROLES.includes(globalRole) && Boolean(orgRole);
  const locked = isContentLocked(state);
  const existingSceneIdentifiers = useMemo(
    () => new Set((version?.memberships ?? []).map((membership) => membership.scene_external_id)),
    [version],
  );

  const tabs: Array<{ id: VersionTab; label: string }> = [
    { id: 'scenes', label: `Escenas (${summary.total})` },
    ...(canApprove && !locked ? [{ id: 'add' as const, label: 'Agregar escenas' }] : []),
    // Desde PUBLISHED el CSV ya está generado y no cambia: los datos nuevos no entrarían.
    ...(canWriteTrainingData && state !== 'PUBLISHED' && state !== 'ARCHIVED'
      ? [{ id: 'training-data' as const, label: 'Datos de entrenamiento' }]
      : []),
    ...(state === 'PUBLISHED' ? [{ id: 'training-file' as const, label: 'CSV de entrenamiento' }] : []),
  ];
  const activeTab = tabs.some((item) => item.id === tab) ? tab : 'scenes';

  const refresh = async (message: string) => {
    setNotice(message);
    await load();
  };

  const selectDataset = (nextId: string) => {
    setDatasetId(nextId);
    setVersionId('');
    setTab('scenes');
    setNotice(null);
  };

  const selectVersion = (nextId: string) => {
    setVersionId(nextId);
    setTab('scenes');
    setNotice(null);
  };

  if (isLoading) {
    return (
      <div className="content-container">
        <div className="card card-body" role="status">
          Cargando datasets...
        </div>
      </div>
    );
  }

  if (loadError) {
    return (
      <div className="content-container">
        <section className="status-banner danger" role="alert">
          <div>
            <h1>No se pudieron cargar los datasets</h1>
            <p>{loadError}</p>
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => void load()}>
              Reintentar
            </button>
          </div>
        </section>
      </div>
    );
  }

  const truncated =
    review?.has_more ||
    review?.has_more_versions ||
    review?.has_more_memberships ||
    review?.has_more_decisions ||
    review?.has_more_org_memberships;

  return (
    <main className="content-container dataset-page">
      <header className="page-head">
        <div>
          <div className="eyebrow">Colaboración · Dataset oficial</div>
          <h1>Revisión de datasets</h1>
          <p className="subtitle">
            Arma cada versión con escenas satelitales, decide cuáles entran, apruébala y
            publícala para generar el CSV de entrenamiento.
          </p>
        </div>
      </header>

      {truncated && (
        <p className="status-banner warning" role="status">
          Hay más datos de los que se muestran (máximo 100 por nivel).
        </p>
      )}

      {datasets.length === 0 ? (
        <section className="card card-body">
          <p className="subtitle">
            No hay datasets visibles. Aparecen los de las organizaciones donde tienes rol de
            administrador, supervisor, investigador o auditor.
          </p>
        </section>
      ) : (
        <div className="dataset-layout">
          <aside className="card dataset-list" aria-label="Datasets">
            <div className="card-head">
              <h2>Datasets ({datasets.length})</h2>
            </div>
            <ul>
              {datasets.map((item) => {
                const latest = [...item.versions].sort(
                  (a, b) => b.version_number - a.version_number,
                )[0];
                const latestState = latest ? versionState(latest) : null;
                const orgName =
                  organizations.find((org) => org.id === item.organization_id)?.name ??
                  'Organización';
                return (
                  <li key={item.id}>
                    <button
                      type="button"
                      className={`dataset-list__item ${item.id === datasetId ? 'is-active' : ''}`}
                      aria-pressed={item.id === datasetId}
                      onClick={() => selectDataset(item.id)}
                    >
                      <strong>{item.name}</strong>
                      <span className="card-note">{orgName}</span>
                      {latest && latestState && (
                        <span className={`badge ${STATE_BADGES[latestState]}`}>
                          v{latest.version_number} · {STATE_LABELS[latestState]}
                        </span>
                      )}
                    </button>
                  </li>
                );
              })}
            </ul>
          </aside>

          {dataset && (
            <section className="dataset-detail">
              <article className="card">
                <div className="card-head">
                  <div>
                    <h2>{dataset.name}</h2>
                    <p className="card-note">
                      {organization?.name ?? 'Organización'} · creado {formatDate(dataset.created_at)}
                      {organization ? ` · tu rol: ${organization.role}` : ''}
                    </p>
                  </div>
                  {versions.length > 0 && (
                    <label className="label dataset-version-select" htmlFor="dataset-version">
                      Versión
                      <select
                        id="dataset-version"
                        className="control"
                        value={version?.id ?? ''}
                        onChange={(event) => selectVersion(event.target.value)}
                      >
                        {versions.map((item) => (
                          <option key={item.id} value={item.id}>
                            v{item.version_number} · {STATE_LABELS[versionState(item)]}
                          </option>
                        ))}
                      </select>
                    </label>
                  )}
                </div>
                {dataset.description && (
                  <div className="card-body">
                    <p className="subtitle">{dataset.description}</p>
                  </div>
                )}
              </article>

              {!version ? (
                <section className="card card-body">
                  <p className="subtitle">Este dataset todavía no tiene versiones.</p>
                </section>
              ) : (
                <>
                  <section className="grid grid-3 dataset-kpis" aria-label="Resumen de la versión">
                    <article className="card kpi">
                      <div className="kpi-icon">S2</div>
                      <div>
                        <div className="kpi-value">{summary.total}</div>
                        <div className="kpi-label">Escenas en la versión</div>
                      </div>
                    </article>
                    <article className="card kpi">
                      <div className="kpi-icon blue">✓</div>
                      <div>
                        <div className="kpi-value">{summary.accepted}</div>
                        <div className="kpi-label">
                          Aceptadas · {summary.rejected} rechazadas
                        </div>
                      </div>
                    </article>
                    <article className="card kpi">
                      <div className="kpi-icon amber">?</div>
                      <div>
                        <div className="kpi-value">{summary.undecided}</div>
                        <div className="kpi-label">Sin decisión</div>
                      </div>
                    </article>
                  </section>

                  <section className="card" aria-label="Estado de la versión">
                    <div className="card-head">
                      <div>
                        <h2>Versión v{version.version_number}</h2>
                        <p className="card-note">
                          Creada {formatDate(version.created_at)}
                          {version.published_at ? ` · publicada ${formatDate(version.published_at)}` : ''}
                        </p>
                      </div>
                      <span className={`badge ${STATE_BADGES[state]}`}>{STATE_LABELS[state]}</span>
                    </div>
                    <div className="card-body">
                      <VersionLifecycle
                        key={version.id}
                        versionId={version.id}
                        state={state}
                        summary={summary}
                        canApprove={canApprove}
                        onChanged={refresh}
                      />
                    </div>
                  </section>

                  {notice && (
                    <p className="status-banner success" role="status">
                      {notice}
                    </p>
                  )}

                  <section className="card">
                    <div className="dataset-tabs" role="tablist" aria-label="Secciones de la versión">
                      {tabs.map((item) => (
                        <button
                          key={item.id}
                          type="button"
                          role="tab"
                          id={`dataset-tab-${item.id}`}
                          aria-selected={activeTab === item.id}
                          aria-controls="dataset-tabpanel"
                          className={`dataset-tab ${activeTab === item.id ? 'is-active' : ''}`}
                          onClick={() => setTab(item.id)}
                        >
                          {item.label}
                        </button>
                      ))}
                    </div>
                    <div
                      id="dataset-tabpanel"
                      role="tabpanel"
                      aria-labelledby={`dataset-tab-${activeTab}`}
                    >
                      {activeTab === 'scenes' && (
                        <SceneReviewTable
                          memberships={version.memberships}
                          canDecide={canApprove}
                          lockedReason={
                            locked
                              ? state === 'APPROVED'
                                ? 'La versión está aprobada: para cambiar escenas o decisiones, devuélvela a borrador.'
                                : 'Las escenas y decisiones de esta versión ya no se pueden cambiar.'
                              : null
                          }
                          onDecided={refresh}
                        />
                      )}
                      {activeTab === 'add' && (
                        <AddScenesPanel
                          key={version.id}
                          versionId={version.id}
                          existingSceneIdentifiers={existingSceneIdentifiers}
                          onAdded={async (message) => {
                            setTab('scenes');
                            await refresh(message);
                          }}
                        />
                      )}
                      {activeTab === 'training-data' && <TrainingDataPanel />}
                      {activeTab === 'training-file' && (
                        <TrainingFilePanel
                          key={version.id}
                          versionId={version.id}
                          datasetName={dataset.name}
                          versionNumber={version.version_number}
                        />
                      )}
                    </div>
                  </section>
                </>
              )}
            </section>
          )}
        </div>
      )}
    </main>
  );
}
