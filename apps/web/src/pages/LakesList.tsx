import { useCallback, useEffect, useState, type KeyboardEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { apiClient } from '../services/apiClient';
import { useAuth } from '../contexts/useAuth';
import type { LakeSummary } from '../types/lake';

interface LakesPage {
  items: LakeSummary[];
  // `null` cuando la respuesta no trae `total` (arreglo plano): se toma como completa.
  total: number | null;
}

const normalizeLakesResponse = (payload: unknown): LakesPage => {
  if (Array.isArray(payload)) {
    return { items: payload as LakeSummary[], total: null };
  }

  if (payload && typeof payload === 'object') {
    const candidate = payload as { items?: unknown; data?: unknown; total?: unknown };
    const total = typeof candidate.total === 'number' ? candidate.total : null;

    if (Array.isArray(candidate.items)) {
      return { items: candidate.items as LakeSummary[], total };
    }

    if (Array.isArray(candidate.data)) {
      return { items: candidate.data as LakeSummary[], total };
    }
  }

  return { items: [], total: null };
};

// GET /api/v1/lakes pagina con `limit` ≤ 100 (por defecto 10). El catálogo pide
// TODAS las páginas: el buscador y el resumen trabajan sobre el catálogo completo.
export const LAKES_PAGE_SIZE = 100;
// Tope de seguridad (10.000 lagos) por si la API devolviera un `total` inconsistente.
const MAX_LAKE_PAGES = 100;

const fetchAllLakes = async (): Promise<{ lakes: LakeSummary[]; total: number }> => {
  const lakes: LakeSummary[] = [];
  let total: number | null = null;

  for (let page = 1; page <= MAX_LAKE_PAGES; page += 1) {
    const response = normalizeLakesResponse(
      await apiClient.get<unknown>(`lakes?page=${page}&limit=${LAKES_PAGE_SIZE}`),
    );
    lakes.push(...response.items);
    total = response.total;

    const isLastPage =
      total === null ||
      response.items.length < LAKES_PAGE_SIZE ||
      lakes.length >= total;
    if (isLastPage) break;
  }

  return { lakes, total: total ?? lakes.length };
};

// GET /api/v1/lakes devuelve `stations_count`; `station_count` se mantiene por compatibilidad.
type LakeListItem = LakeSummary & { stations_count?: number };

const getStationCount = (lake: LakeListItem): number => {
  if (typeof lake.stations_count === 'number') {
    return lake.stations_count;
  }

  if (typeof lake.station_count === 'number') {
    return lake.station_count;
  }

  if ('stations' in lake && Array.isArray(lake.stations)) {
    return lake.stations.length;
  }

  return 0;
};

const isForbiddenError = (error: unknown): boolean =>
  Boolean(error && typeof error === 'object' && 'status' in error && error.status === 403);

export function LakesList() {
  const navigate = useNavigate();
  const { user } = useAuth();
  const role = String(
    user?.app_metadata?.role ?? '',
  ).toLowerCase();
  const canCreateLake = ['administrador', 'investigador'].includes(role);
  const [lakes, setLakes] = useState<LakeSummary[]>([]);
  const [totalLakes, setTotalLakes] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [isForbidden, setIsForbidden] = useState(false);
  const [query, setQuery] = useState('');

  const fetchLakes = useCallback(async (isManual = false) => {
    if (isManual) {
      setLoading(true);
      setError(null);
    }

    try {
      const result = await fetchAllLakes();
      setLakes(result.lakes);
      setTotalLakes(result.total);
      setError(null);
      setIsForbidden(false);
    } catch (err) {
      setIsForbidden(isForbiddenError(err));
      setError(err instanceof Error ? err.message : 'No se pudo cargar la lista de lagos.');
      setLakes([]);
      setTotalLakes(0);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void fetchLakes();
  }, [fetchLakes]);

  const handleRowNavigation = (id: string) => {
    navigate(`/lakes/${id}`);
  };

  const handleRowKeyDown = (event: KeyboardEvent<HTMLDivElement>, id: string) => {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      handleRowNavigation(id);
    }
  };

  const getStatusClass = (status: string | undefined) => {
    const normalizedStatus = status?.toLowerCase() ?? 'default';
    if (normalizedStatus === 'active' || normalizedStatus === 'activo') return 'public';
    if (normalizedStatus === 'inactive' || normalizedStatus === 'inactivo') return 'reported';
    return normalizedStatus;
  };

  const renderStatusIcon = (status: string | undefined) => {
    const isActive = ['active', 'activo'].includes(status?.toLowerCase() ?? '');
    return (
      <svg aria-hidden="true" width="13" height="13" viewBox="0 0 16 16" fill="none">
        {isActive ? (
          <path d="m3 8 3.2 3.2L13 4.5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
        ) : (
          <circle cx="8" cy="8" r="5.25" stroke="currentColor" strokeWidth="1.5" />
        )}
      </svg>
    );
  };

  const normalizedQuery = query.trim().toLowerCase();
  const filteredLakes = normalizedQuery
    ? lakes.filter((lake) =>
        `${lake.name} ${lake.region}`.toLowerCase().includes(normalizedQuery),
      )
    : lakes;
  const totalStations = lakes.reduce(
    (sum, lake) => sum + getStationCount(lake),
    0,
  );
  const regionsCount = new Set(lakes.map((lake) => lake.region)).size;

  return (
    <div className="lakes-list-page">
      <header className="page-head">
        <div>
          <p className="eyebrow">Catálogo</p>
          <h1>Listado de Lagos</h1>
          <p className="subtitle">
            Lagos monitoreados por AquaBloom Sur. Abre un lago para ver su
            polígono en el mapa, sus estaciones y las escenas Sentinel-2
            disponibles.
          </p>
        </div>
        {canCreateLake && (
          <div className="head-actions">
            <Link to="/lakes/new" className="btn btn-primary">
              + Registrar Lago
            </Link>
          </div>
        )}
      </header>

      {loading && (
        <div className="state-panel state-panel--loading" role="status" aria-live="polite">
          Cargando lagos activos...
        </div>
      )}

      {!loading && error && (
        isForbidden ? (
          <div className="page-state page-state--forbidden" role="alert">
            <span className="page-state__icon" aria-hidden="true">🔒</span>
            <div>
              <h2>Acceso denegado</h2>
              <p>No tienes permisos para consultar los lagos.</p>
            </div>
          </div>
        ) : (
          <div className="state-panel state-panel--error" role="alert">
            <p>{error}</p>
            <button type="button" className="btn btn-primary" onClick={() => void fetchLakes(true)}>
              Reintentar
            </button>
          </div>
        )
      )}

      {!loading && !error && lakes.length === 0 && (
        <div className="state-panel state-panel--empty">
          No hay lagos activos registrados en este momento.
        </div>
      )}

      {!loading && !error && lakes.length > 0 && (
        <div className="lakes-layout">
          <section className="card lakes-catalog" aria-labelledby="lakes-catalog-title">
            <div className="card-head">
              <div>
                <h2 id="lakes-catalog-title">Lagos del catálogo</h2>
                <p className="card-note">Selecciona un lago para abrir su ficha.</p>
              </div>
              <label className="lakes-search">
                <span className="sr-only">Buscar lago por nombre o región</span>
                <svg viewBox="0 0 24 24" aria-hidden="true">
                  <circle cx="11" cy="11" r="6.5" />
                  <path d="m16 16 4 4" />
                </svg>
                <input
                  type="search"
                  placeholder="Buscar por nombre o región..."
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                />
              </label>
            </div>

            <div className="lake-list">
              <div className="lake-list-head" aria-hidden="true">
                <span>Nombre</span>
                <span>Región</span>
                <span>Estado</span>
                <span>Cantidad de estaciones</span>
                <span>Acción</span>
              </div>
              {filteredLakes.length === 0 && (
                <p className="lake-list-empty">
                  Ningún lago coincide con «{query.trim()}».
                </p>
              )}
              {filteredLakes.map((lake) => {
                const isActive = ['active', 'activo'].includes(
                  lake.status?.toLowerCase() ?? '',
                );
                return (
                  <div
                    key={lake.id}
                    className="lake-row lake-list-row"
                    onClick={() => handleRowNavigation(lake.id)}
                    onKeyDown={(event) => handleRowKeyDown(event, lake.id)}
                    tabIndex={0}
                    role="button"
                    aria-label={`Ver detalle del lago ${lake.name}`}
                  >
                    <span className="lake-name">
                      <span className="lake-symbol" aria-hidden="true">
                        <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
                          <path d="M1.5 9.5c2-2 3.5 2 6.5 0s4.5 2 6.5 0M1.5 12.5c2-2 3.5 2 6.5 0s4.5 2 6.5 0" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                        </svg>
                      </span>
                      <span>{lake.name}</span>
                    </span>
                    <span className="metric-mini">{lake.region}</span>
                    <span className={`badge no-dot ${getStatusClass(lake.status)}`}>
                      {renderStatusIcon(lake.status)}
                      {lake.status ?? 'Sin estado'}
                    </span>
                    <span className="metric-mini lake-station-count">
                      {getStationCount(lake)}
                    </span>
                    <span>
                      <button
                        type="button"
                        className={`btn btn-sm ${isActive ? 'btn-primary' : 'btn-secondary'}`}
                        onClick={(event) => {
                          event.stopPropagation();
                          handleRowNavigation(lake.id);
                        }}
                      >
                        Ver detalle
                      </button>
                    </span>
                  </div>
                );
              })}
            </div>
          </section>

          <aside className="lakes-aside">
            <section className="card">
              <div className="card-head">
                <h2>Resumen del catálogo</h2>
              </div>
              <dl className="lakes-stats">
                <div>
                  <dt>Total de lagos</dt>
                  <dd>{totalLakes}</dd>
                </div>
                <div>
                  <dt>Estaciones totales</dt>
                  <dd>{totalStations}</dd>
                </div>
                <div>
                  <dt>Regiones</dt>
                  <dd>{regionsCount}</dd>
                </div>
              </dl>
            </section>

            <section className="card">
              <div className="card-head">
                <h2>Qué encontrarás en cada lago</h2>
              </div>
              <ol className="lakes-steps">
                <li>
                  <span>1</span>
                  <div>
                    <strong>Área de análisis</strong>
                    <p>Polígono del lago sobre el mapa base.</p>
                  </div>
                </li>
                <li>
                  <span>2</span>
                  <div>
                    <strong>Escenas Sentinel-2</strong>
                    <p>Búsqueda por fecha y nubosidad del lago.</p>
                  </div>
                </li>
                <li>
                  <span>3</span>
                  <div>
                    <strong>Estaciones asociadas</strong>
                    <p>Puntos de muestreo en terreno.</p>
                  </div>
                </li>
              </ol>
            </section>
          </aside>
        </div>
      )}
    </div>
  );
}
