import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { ListPageState } from '../components/ListPageState';
import { apiClient } from '../services/apiClient';
import { fetchAllLakes } from '../services/lakesCatalog';
import type { LakeSummary } from '../types/lake';

interface StationSummary {
  id: string;
  lake_id: string;
  code: string;
  name: string;
  status: string;
}

interface LakeStation {
  lake: LakeSummary;
  station: StationSummary;
}

type StatusFilter = 'active' | 'inactive' | 'all';

const STATUS_FILTERS: Array<{ value: StatusFilter; label: string }> = [
  { value: 'active', label: 'Activas' },
  { value: 'inactive', label: 'Inactivas' },
  { value: 'all', label: 'Todas' },
];

const EMPTY_FILTER_MESSAGES: Record<StatusFilter, string> = {
  active: 'No hay estaciones activas registradas.',
  inactive: 'No hay estaciones inactivas registradas.',
  all: 'No hay estaciones registradas.',
};

const isForbiddenError = (error: unknown): boolean =>
  Boolean(error && typeof error === 'object' && 'status' in error && error.status === 403);

const isActiveStation = (station: StationSummary): boolean =>
  station.status.trim().toLowerCase() === 'active';

const matchesFilter = (station: StationSummary, filter: StatusFilter): boolean => {
  if (filter === 'all') return true;
  return filter === 'active' ? isActiveStation(station) : !isActiveStation(station);
};

function renderStationStatus(status: string) {
  const normalized = status.trim().toLowerCase();
  if (normalized === 'active') {
    return (
      <span className="badge validated">
        <span aria-hidden="true">✓</span> Activa
      </span>
    );
  }
  return (
    <span className="badge draft">
      <span aria-hidden="true">○</span> Inactiva
    </span>
  );
}

export function StationsList() {
  const [stations, setStations] = useState<LakeStation[]>([]);
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('active');
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [isForbidden, setIsForbidden] = useState(false);

  const fetchStations = useCallback(async (isRetry = false) => {
    if (isRetry) {
      setIsLoading(true);
      setError(null);
    }

    try {
      // Todas las estaciones (sin `status_filter`) de todos los lagos activos;
      // el filtro por estado se aplica en la página sin volver a consultar la API.
      const { lakes } = await fetchAllLakes();
      const stationGroups = await Promise.all(
        lakes.map(async (lake) => {
          const lakeStations = await apiClient.get<StationSummary[]>(
            `lakes/${lake.id}/stations`,
          );
          return lakeStations.map((station) => ({ lake, station }));
        }),
      );

      setStations(stationGroups.flat());
      setError(null);
      setIsForbidden(false);
    } catch (fetchError) {
      setIsForbidden(isForbiddenError(fetchError));
      setError(
        fetchError instanceof Error
          ? fetchError.message
          : 'No se pudieron cargar las estaciones.',
      );
      setStations([]);
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void fetchStations();
  }, [fetchStations]);

  const counts: Record<StatusFilter, number> = {
    active: stations.filter(({ station }) => isActiveStation(station)).length,
    inactive: stations.filter(({ station }) => !isActiveStation(station)).length,
    all: stations.length,
  };
  const visibleStations = stations.filter(({ station }) =>
    matchesFilter(station, statusFilter),
  );
  const activeFilterLabel =
    STATUS_FILTERS.find((filter) => filter.value === statusFilter)?.label ?? '';

  return (
    <ListPageState
      eyebrow="Catálogo"
      title="Estaciones"
      isLoading={isLoading}
      loadingMessage="Cargando estaciones..."
      error={error}
      isEmpty={stations.length === 0}
      emptyMessage="No hay estaciones registradas."
      onRetry={() => void fetchStations(true)}
      isForbidden={isForbidden}
      forbiddenMessage="No tienes permisos para consultar las estaciones."
    >
      <section className="card" aria-label="Listado de estaciones">
        <div className="card-head">
          <div>
            <h2>Red de Estaciones Monitoreadas</h2>
            <p className="card-note">
              Estaciones asociadas a los lagos activos de la plataforma.
            </p>
          </div>
          <span className="badge restricted">
            <span aria-hidden="true">📍</span> {visibleStations.length}{' '}
            {visibleStations.length === 1 ? 'estación' : 'estaciones'}
          </span>
        </div>

        <div
          className="status-filter"
          role="group"
          aria-label="Filtrar estaciones por estado"
        >
          {STATUS_FILTERS.map((filter) => (
            <button
              key={filter.value}
              type="button"
              className={`btn btn-sm ${statusFilter === filter.value ? 'btn-primary' : 'btn-secondary'}`}
              aria-pressed={statusFilter === filter.value}
              onClick={() => setStatusFilter(filter.value)}
            >
              {filter.label} ({counts[filter.value]})
            </button>
          ))}
        </div>

        {visibleStations.length === 0 ? (
          <div className="card-body">
            <p className="subtitle" role="status">
              {EMPTY_FILTER_MESSAGES[statusFilter]}
            </p>
          </div>
        ) : (
          <div className="table-wrap">
            <table aria-label={`Estaciones: ${activeFilterLabel}`}>
              <thead>
                <tr>
                  <th>Estación</th>
                  <th>Código</th>
                  <th>Lago</th>
                  <th>Región</th>
                  <th>Estado</th>
                  <th>Acción</th>
                </tr>
              </thead>
              <tbody>
                {visibleStations.map(({ lake, station }) => (
                  <tr key={station.id}>
                    <td className="cell-title">{station.name}</td>
                    <td>
                      <span className="code-pill">{station.code}</span>
                    </td>
                    <td>{lake.name}</td>
                    <td>{lake.region}</td>
                    <td>{renderStationStatus(station.status)}</td>
                    <td>
                      <Link
                        className="btn btn-secondary btn-sm"
                        to={`/lakes/${lake.id}`}
                      >
                        Ver lago
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </ListPageState>
  );
}
