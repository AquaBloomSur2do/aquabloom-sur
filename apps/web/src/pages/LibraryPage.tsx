import { useEffect, useState } from 'react';
import { Link, useLocation, useSearchParams } from 'react-router-dom';
import {
  fetchActiveLibraryLakes,
  fetchLibraryResources,
  type LibraryLakeOption,
  type LibraryResource,
} from '../services/library';

export function LibraryPage() {
  const [lakes, setLakes] = useState<LibraryLakeOption[]>([]);
  const [searchParams, setSearchParams] = useSearchParams();
  const location = useLocation();
  const selectedLakeId = searchParams.get('lake_id') ?? '';
  const [loadingLakes, setLoadingLakes] = useState(true);
  const [lakesError, setLakesError] = useState<string | null>(null);
  const [lakesRetry, setLakesRetry] = useState(0);
  const [resources, setResources] = useState<LibraryResource[]>([]);
  const [loadingResources, setLoadingResources] = useState(true);
  const [resourcesError, setResourcesError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();

    const loadLakes = async () => {
      setLoadingLakes(true);
      setLakesError(null);
      try {
        const activeLakes = await fetchActiveLibraryLakes(controller.signal);
        if (!controller.signal.aborted) {
          setLakes(activeLakes);
        }
      } catch (error) {
        if (!controller.signal.aborted) {
          setLakesError(
            error instanceof Error ? error.message : 'No se pudieron cargar los lagos.',
          );
        }
      } finally {
        if (!controller.signal.aborted) {
          setLoadingLakes(false);
        }
      }
    };

    void loadLakes();
    return () => controller.abort();
  }, [lakesRetry]);

  useEffect(() => {
    const controller = new AbortController();

    const loadResources = async () => {
      setLoadingResources(true);
      setResourcesError(null);
      setResources([]);
      try {
        const visibleResources = await fetchLibraryResources(
          selectedLakeId,
          controller.signal,
        );
        if (!controller.signal.aborted) {
          setResources(visibleResources);
        }
      } catch (error) {
        if (!controller.signal.aborted) {
          setResourcesError(
            error instanceof Error
              ? error.message
              : 'No se pudieron cargar los recursos de Biblioteca.',
          );
        }
      } finally {
        if (!controller.signal.aborted) {
          setLoadingResources(false);
        }
      }
    };

    void loadResources();
    return () => controller.abort();
  }, [selectedLakeId]);

  const selectedLake = lakes.find((lake) => lake.id === selectedLakeId);

  const updateLakeFilter = (lakeId: string) => {
    const nextSearchParams = new URLSearchParams(searchParams);
    if (lakeId) {
      nextSearchParams.set('lake_id', lakeId);
    } else {
      nextSearchParams.delete('lake_id');
    }
    setSearchParams(nextSearchParams);
  };

  return (
    <section className="library-page">
      <header className="lakes-header">
        <div>
          <p className="eyebrow">Biblioteca</p>
          <h1>Recursos de Biblioteca</h1>
        </div>
      </header>

      <section className="card" aria-label="Filtro de Biblioteca por lago">
        <label className="label" htmlFor="library-lake-filter">
          Filtrar por lago
        </label>
        <select
          id="library-lake-filter"
          className="control"
          aria-label="Filtrar recursos por lago"
          value={selectedLakeId}
          onChange={(event) => updateLakeFilter(event.target.value)}
          disabled={loadingLakes || lakesError !== null || lakes.length === 0}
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
            onClick={() => updateLakeFilter('')}
          >
            Limpiar filtro
          </button>
        )}

        {loadingLakes && (
          <p role="status" aria-live="polite">
            Cargando lagos activos…
          </p>
        )}
        {!loadingLakes && lakesError && (
          <div role="alert">
            <p>
              No se pudo cargar el filtro de lagos. Puedes consultar Biblioteca sin
              filtrar. {lakesError}
            </p>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => setLakesRetry((attempt) => attempt + 1)}
            >
              Reintentar carga de lagos
            </button>
          </div>
        )}
        {!loadingLakes && !lakesError && lakes.length === 0 && (
          <p role="status">No hay lagos activos disponibles para filtrar.</p>
        )}
      </section>

      <section aria-label="Recursos de Biblioteca">
        <h2>Recursos</h2>
        {loadingResources ? (
          <div className="page-state page-state--loading" role="status" aria-live="polite">
            <p>Cargando recursos de Biblioteca…</p>
          </div>
        ) : resourcesError ? (
          <div className="page-state page-state--error" role="alert">
            <p>{resourcesError}</p>
          </div>
        ) : resources.length === 0 ? (
          <div className="page-state page-state--empty" role="status">
            <p>
              {selectedLake
                ? `No hay recursos visibles vinculados a ${selectedLake.name}.`
                : 'No hay recursos visibles en Biblioteca.'}
            </p>
          </div>
        ) : (
          <ul className="library-resource-list">
            {resources.map((resource) => (
              <li className="card" key={resource.id}>
                <Link
                  to={`/library/${encodeURIComponent(resource.id)}${location.search}`}
                  state={{ resource }}
                >
                  <h3>{resource.title}</h3>
                  <p>{resource.resource_type}</p>
                  <span>Ver ficha</span>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </section>
    </section>
  );
}
