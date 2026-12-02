import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { DashboardCard } from '../components/DashboardCard';
import { useAuth } from '../contexts/useAuth';
import { apiClient } from '../services/apiClient';

/** GET /api/v1/dashboard/summary: conteos reales calculados por la API. */
interface DashboardSummary {
  active_lakes_count: number;
  active_stations_count: number;
  visible_organizations_count: number;
}

interface ProfileSummary {
  id: string;
}

/** GET /api/v1/dashboard/lake-activity: lagos activos por último registro subido. */
interface CoverageLake {
  id: string;
  name: string;
  region: string;
  status: string;
  active_stations_count: number;
  last_activity_at: string | null;
  last_activity_source: 'sample' | 'scene' | null;
}

const COVERAGE_LIMIT = 5;

const errorMessage = (err: unknown, fallback: string) =>
  err instanceof Error ? err.message : fallback;

const ACTIVITY_SOURCE_LABELS: Record<NonNullable<CoverageLake['last_activity_source']>, string> = {
  sample: 'Muestra',
  scene: 'Escena',
};

const formatActivityDate = (value: string): string => {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleDateString('es-CL', { day: '2-digit', month: 'short', year: 'numeric' });
};

const greeting = () => {
  const hour = new Date().getHours();
  if (hour < 12) return 'Buenos días';
  if (hour < 20) return 'Buenas tardes';
  return 'Buenas noches';
};

const WORKFLOW = [
  ['Aporte comunitario', 'Dataset o informe'],
  ['Revisión segura', 'Metadatos y licencia'],
  ['Biblioteca', 'Recurso compartido'],
  ['Evaluación científica', 'Calidad para modelar'],
  ['Dataset oficial', 'Incorporación curada'],
] as const;

const KpiIcon = ({ children }: { children: React.ReactNode }) => (
  <svg
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="1.8"
    strokeLinecap="round"
    strokeLinejoin="round"
  >
    {children}
  </svg>
);

export const Dashboard: React.FC = () => {
  const { user } = useAuth();
  const role = String(user?.app_metadata?.role ?? '').toLowerCase();
  const isAdmin = role === 'administrador' || role === 'admin';
  const canCreateLake = ['administrador', 'investigador'].includes(role);

  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [summaryError, setSummaryError] = useState<string | null>(null);
  const [isLoadingSummary, setIsLoadingSummary] = useState(true);

  const [usersCount, setUsersCount] = useState<number | null>(null);
  const [usersError, setUsersError] = useState<string | null>(null);
  const [isLoadingUsers, setIsLoadingUsers] = useState(true);

  const [lakes, setLakes] = useState<CoverageLake[]>([]);
  const [lakesError, setLakesError] = useState<string | null>(null);
  const [isLoadingLakes, setIsLoadingLakes] = useState(true);

  useEffect(() => {
    let isMounted = true;

    apiClient
      .get<DashboardSummary>('dashboard/summary')
      .then((data) => {
        if (isMounted) setSummary(data ?? null);
      })
      .catch((err: unknown) => {
        if (isMounted) {
          setSummaryError(errorMessage(err, 'Error al cargar el resumen'));
        }
      })
      .finally(() => {
        if (isMounted) setIsLoadingSummary(false);
      });

    apiClient
      .get<ProfileSummary[]>('dashboard/profiles')
      .then((data) => {
        if (isMounted) setUsersCount(Array.isArray(data) ? data.length : 0);
      })
      .catch((err: unknown) => {
        if (isMounted) {
          setUsersError(errorMessage(err, 'Error al cargar usuarios'));
        }
      })
      .finally(() => {
        if (isMounted) setIsLoadingUsers(false);
      });

    apiClient
      .get<CoverageLake[]>(`dashboard/lake-activity?limit=${COVERAGE_LIMIT}`)
      .then((data) => {
        if (isMounted) setLakes(Array.isArray(data) ? data : []);
      })
      .catch((err: unknown) => {
        if (isMounted) {
          setLakesError(errorMessage(err, 'No se pudo cargar la cobertura.'));
        }
      })
      .finally(() => {
        if (isMounted) setIsLoadingLakes(false);
      });

    return () => {
      isMounted = false;
    };
  }, []);

  return (
    <div className="dashboard-page">
      <header className="page-head">
        <div>
          <span className="eyebrow">Resumen operativo</span>
          <h1>{greeting()}</h1>
          <p className="subtitle">
            Monitorea el catálogo de lagos, la red de estaciones y la actividad
            de la comunidad científica de AquaBloom Sur.
          </p>
        </div>
        <div className="head-actions">
          <Link to="/library" className="btn btn-secondary">
            Explorar biblioteca
          </Link>
          <Link to="/datasets/review" className="btn btn-primary">
            Revisar datasets
          </Link>
        </div>
      </header>

      <div className="dashboard-kpi-grid">
        <DashboardCard
          title="Lagos activos"
          count={summary?.active_lakes_count ?? null}
          isLoading={isLoadingSummary}
          error={summaryError}
          linkTo="/lakes"
          linkLabel="Ver lagos"
          tone="sky"
          icon={
            <KpiIcon>
              <path d="M2 15c2.5-2.5 4.5 2.5 7.5 0s5 2.5 7.5 0 3.5-1 5-1" />
              <path d="M12 3c-2 3-4 5.2-4 7.5a4 4 0 0 0 8 0C16 8.2 14 6 12 3Z" />
            </KpiIcon>
          }
        />
        <DashboardCard
          title="Estaciones activas"
          count={summary?.active_stations_count ?? null}
          isLoading={isLoadingSummary}
          error={summaryError}
          linkTo="/stations"
          linkLabel="Ver estaciones"
          tone="cyan"
          icon={
            <KpiIcon>
              <path d="M12 21s-6-5.4-6-10a6 6 0 0 1 12 0c0 4.6-6 10-6 10Z" />
              <circle cx="12" cy="11" r="2.2" />
            </KpiIcon>
          }
        />
        <DashboardCard
          title="Organizaciones"
          count={summary?.visible_organizations_count ?? null}
          isLoading={isLoadingSummary}
          error={summaryError}
          linkTo={isAdmin ? '/organizations' : undefined}
          linkLabel="Ver organizaciones"
          tone="violet"
          icon={
            <KpiIcon>
              <path d="M4 21V5.5A1.5 1.5 0 0 1 5.5 4h7A1.5 1.5 0 0 1 14 5.5V21" />
              <path d="M14 10h4.5a1.5 1.5 0 0 1 1.5 1.5V21M3 21h18M8 8h2M8 12h2M8 16h2" />
            </KpiIcon>
          }
        />
        <DashboardCard
          title="Usuarios registrados"
          count={usersCount}
          isLoading={isLoadingUsers}
          error={usersError}
          linkTo={isAdmin ? '/organizations' : undefined}
          linkLabel="Administrar usuarios"
          tone="amber"
          icon={
            <KpiIcon>
              <circle cx="9" cy="8" r="3.5" />
              <path d="M2.5 20a6.5 6.5 0 0 1 13 0M16 4.5a3.5 3.5 0 0 1 0 7M18.5 20a6.5 6.5 0 0 0-2.5-5.1" />
            </KpiIcon>
          }
        />
      </div>

      <div className="dashboard-columns">
        <section className="card" aria-labelledby="coverage-title">
          <div className="card-head">
            <div>
              <h2 id="coverage-title">Cobertura por lago</h2>
              <p className="card-note">
                Lagos con los registros subidos más recientes (muestras o escenas).
              </p>
            </div>
            {canCreateLake && (
              <Link to="/lakes/new" className="btn btn-secondary btn-sm">
                + Registrar lago
              </Link>
            )}
          </div>
          <div className="card-body coverage-list">
            {isLoadingLakes ? (
              <div className="skeleton-loader coverage-skeleton">
                <span className="visually-hidden">Cargando cobertura...</span>
              </div>
            ) : lakesError ? (
              <p className="coverage-empty" role="alert">
                {lakesError}
              </p>
            ) : lakes.length === 0 ? (
              <p className="coverage-empty">
                Aún no hay lagos activos en el catálogo.
              </p>
            ) : (
              lakes.map((lake) => {
                const stations = lake.active_stations_count;
                const lastActivity =
                  lake.last_activity_at && lake.last_activity_source
                    ? `${ACTIVITY_SOURCE_LABELS[lake.last_activity_source]} · ${formatActivityDate(lake.last_activity_at)}`
                    : null;
                return (
                  <Link
                    key={lake.id}
                    to={`/lakes/${lake.id}`}
                    className="coverage-row"
                  >
                    <span className="coverage-icon" aria-hidden="true">
                      <svg viewBox="0 0 24 24">
                        <path d="M5 13.5C5 9 8.5 6 12.5 6S20 8.5 20 12s-3 6-7.5 6S5 17 5 13.5Z" />
                      </svg>
                    </span>
                    <span className="coverage-copy">
                      <strong>{lake.name}</strong>
                      <small>
                        {lake.region} · {stations}{' '}
                        {stations === 1 ? 'estación activa' : 'estaciones activas'}
                      </small>
                    </span>
                    <span
                      className={`badge ${lastActivity ? 'public' : 'draft'}`}
                      title={lastActivity ? 'Último registro subido' : undefined}
                    >
                      {lastActivity ?? 'Sin registros'}
                    </span>
                  </Link>
                );
              })
            )}
          </div>
        </section>

        <section className="card" aria-labelledby="pilot-title">
          <div className="card-head">
            <div>
              <h2 id="pilot-title">Piloto científico</h2>
              <p className="card-note">Accesos a las tareas del equipo.</p>
            </div>
          </div>
          <ul className="pilot-list">
            <li>
              <span className="pilot-dot">C</span>
              <div>
                <strong>Cobertura actual</strong>
                <p>
                  {summary
                    ? `${summary.active_lakes_count} ${summary.active_lakes_count === 1 ? 'lago activo' : 'lagos activos'} en el sur de Chile.`
                    : 'Lagos monitoreados en el sur de Chile.'}
                </p>
              </div>
            </li>
            <li>
              <span className="pilot-dot">R</span>
              <div>
                <strong>Revisión de datasets</strong>
                <p>
                  <Link to="/datasets/review">Revisar y aprobar candidatos</Link>{' '}
                  antes de publicarlos.
                </p>
              </div>
            </li>
            <li>
              <span className="pilot-dot">B</span>
              <div>
                <strong>Biblioteca colaborativa</strong>
                <p>
                  <Link to="/library">Compartir y consultar recursos</Link>{' '}
                  aportados por la comunidad.
                </p>
              </div>
            </li>
            <li>
              <span className="pilot-dot">E</span>
              <div>
                <strong>Red de estaciones</strong>
                <p>
                  {summary
                    ? `${summary.active_stations_count} ${summary.active_stations_count === 1 ? 'estación activa' : 'estaciones activas'} en terreno.`
                    : 'Estaciones de muestreo asociadas a cada lago.'}
                </p>
              </div>
            </li>
          </ul>
        </section>
      </div>

      <ol className="workflow-strip card" aria-label="Flujo de datos científicos">
        {WORKFLOW.map(([title, detail], index) => (
          <li key={title}>
            <span className="workflow-step">{index + 1}</span>
            <span>
              <strong>{title}</strong>
              <small>{detail}</small>
            </span>
          </li>
        ))}
      </ol>
    </div>
  );
};
