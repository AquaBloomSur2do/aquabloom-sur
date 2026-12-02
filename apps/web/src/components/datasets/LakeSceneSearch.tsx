import type { LakeScenesState } from './useLakeScenes';

interface LakeSceneSearchProps {
  state: LakeScenesState;
  /** Prefijo de los `id` de los campos, para usar el buscador dos veces en la página. */
  idPrefix: string;
}

/** Lago + rango de fechas + "Buscar escenas". */
export function LakeSceneSearch({ state, idPrefix }: LakeSceneSearchProps) {
  return (
    <form
      className="dataset-search"
      onSubmit={(event) => {
        event.preventDefault();
        void state.search();
      }}
    >
      <label className="label" htmlFor={`${idPrefix}-lake`}>
        Lago
        <select
          id={`${idPrefix}-lake`}
          className="control"
          value={state.lakeId}
          onChange={(event) => state.selectLake(event.target.value)}
          required
        >
          <option value="">Selecciona un lago</option>
          {state.lakes.map((lake) => (
            <option key={lake.id} value={lake.id}>
              {lake.name} · {lake.region}
            </option>
          ))}
        </select>
      </label>
      <label className="label" htmlFor={`${idPrefix}-start`}>
        Desde
        <input
          id={`${idPrefix}-start`}
          className="control"
          type="date"
          value={state.startDate}
          onChange={(event) => state.setStartDate(event.target.value)}
          required
        />
      </label>
      <label className="label" htmlFor={`${idPrefix}-end`}>
        Hasta
        <input
          id={`${idPrefix}-end`}
          className="control"
          type="date"
          value={state.endDate}
          onChange={(event) => state.setEndDate(event.target.value)}
          required
        />
      </label>
      <button
        type="submit"
        className="btn btn-secondary"
        disabled={!state.lakeId || state.isSearching}
      >
        {state.isSearching ? 'Buscando...' : 'Buscar escenas'}
      </button>
      {state.lakesError && (
        <p className="card-note dataset-search__message" role="alert">
          {state.lakesError}
        </p>
      )}
      {state.searchError && (
        <p className="card-note dataset-search__message" role="alert">
          {state.searchError}
        </p>
      )}
    </form>
  );
}
