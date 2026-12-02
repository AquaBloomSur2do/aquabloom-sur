import { useEffect, useState, type FormEvent } from 'react';
import { apiClient } from '../../services/apiClient';
import { datasetsApi, describeDatasetError } from '../../services/datasets';
import { LakeSceneSearch } from './LakeSceneSearch';
import { useLakeScenes } from './useLakeScenes';

interface StationOption {
  id: string;
  code: string;
  name: string;
}

/**
 * Registra una muestra de clorofila-a en una estación del lago y la enlaza a una
 * escena con su valor NDCI (`POST /samples` + `POST /observations`). Son las filas
 * que la publicación escribe en el CSV de entrenamiento.
 */
export function TrainingDataPanel() {
  const search = useLakeScenes();
  const [stations, setStations] = useState<StationOption[]>([]);
  const [stationsError, setStationsError] = useState<string | null>(null);
  const [sceneId, setSceneId] = useState('');
  const [stationId, setStationId] = useState('');
  const [chlorophyll, setChlorophyll] = useState('');
  const [ndci, setNdci] = useState('');
  const [quality, setQuality] = useState<'OPTIMA' | 'ACEPTABLE'>('ACEPTABLE');
  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);

  const { lakeId } = search;

  useEffect(() => {
    if (!lakeId) return;
    let active = true;
    apiClient
      .get<StationOption[]>(`lakes/${lakeId}/stations?status_filter=active`)
      .then((result) => {
        if (!active) return;
        setStations(result);
        setStationsError(result.length === 0 ? 'El lago no tiene estaciones activas.' : null);
      })
      .catch((loadError: unknown) => {
        if (!active) return;
        setStations([]);
        setStationsError(describeDatasetError(loadError, 'No se pudieron cargar las estaciones.'));
      });
    return () => {
      active = false;
    };
  }, [lakeId]);

  // Al cambiar de lago se limpia lo elegido del lago anterior.
  const selectLake = (nextLakeId: string) => {
    search.selectLake(nextLakeId);
    setStations([]);
    setStationsError(null);
    setSceneId('');
    setStationId('');
  };

  const scene = search.scenes.find((item) => item.id === sceneId);
  const chlorophyllValue = Number(chlorophyll);
  const ndciValue = Number(ndci);
  const isValid =
    Boolean(scene && stationId) &&
    chlorophyll.trim() !== '' &&
    Number.isFinite(chlorophyllValue) &&
    chlorophyllValue >= 0 &&
    ndci.trim() !== '' &&
    Number.isFinite(ndciValue) &&
    ndciValue >= -1 &&
    ndciValue <= 1;

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!scene || !isValid) return;
    setIsSaving(true);
    setError(null);
    setSuccess(null);
    try {
      const sample = await datasetsApi.createSample({
        station_id: stationId,
        chlorophyll_a_ug_l: chlorophyllValue,
        // La muestra se fecha el día de la captura de la escena (mediodía UTC).
        collected_at: `${scene.acquisition_date}T12:00:00Z`,
        metadata: { source: 'dataset-ui', scene_identifier: scene.scene_identifier },
      });
      try {
        await datasetsApi.createNdciObservation({
          scene_id: scene.id,
          sample_id: sample.id,
          index_value: ndciValue,
          quality,
        });
      } catch (observationError) {
        throw new Error(
          `La muestra se guardó (${sample.id}), pero no la observación NDCI: ${describeDatasetError(
            observationError,
            'error desconocido',
          )}`,
          { cause: observationError },
        );
      }
      setChlorophyll('');
      setNdci('');
      setSuccess(
        `Datos guardados para ${scene.scene_identifier}: clorofila-a ${chlorophyllValue} µg/L y NDCI ${ndciValue}.`,
      );
    } catch (saveError) {
      setError(describeDatasetError(saveError, 'No se pudieron guardar los datos.'));
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <div className="card-body dataset-panel">
      <p className="card-note">
        El CSV de entrenamiento toma cada escena <strong>aceptada</strong> que tenga una
        observación NDCI enlazada a una muestra de clorofila-a de una estación del mismo
        lago. Registra aquí esos pares antes de publicar.
      </p>
      <LakeSceneSearch state={{ ...search, selectLake }} idPrefix="training-data" />

      {search.hasSearched && search.scenes.length === 0 && (
        <p className="subtitle" role="status">
          No hay escenas registradas en ese rango.
        </p>
      )}

      {search.scenes.length > 0 && (
        <form className="dataset-training-form" onSubmit={(event) => void submit(event)}>
          <div className="grid grid-2">
            <label className="label" htmlFor="training-scene">
              Escena
              <select
                id="training-scene"
                className="control"
                value={sceneId}
                onChange={(event) => setSceneId(event.target.value)}
                required
              >
                <option value="">Selecciona una escena</option>
                {search.scenes.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.scene_identifier} ({item.acquisition_date})
                  </option>
                ))}
              </select>
            </label>
            <label className="label" htmlFor="training-station">
              Estación de muestreo
              <select
                id="training-station"
                className="control"
                value={stationId}
                onChange={(event) => setStationId(event.target.value)}
                required
              >
                <option value="">Selecciona una estación</option>
                {stations.map((station) => (
                  <option key={station.id} value={station.id}>
                    {station.code} · {station.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="label" htmlFor="training-chlorophyll">
              Clorofila-a (µg/L)
              <input
                id="training-chlorophyll"
                className="control"
                type="number"
                min={0}
                step="any"
                value={chlorophyll}
                onChange={(event) => setChlorophyll(event.target.value)}
                required
              />
            </label>
            <label className="label" htmlFor="training-ndci">
              NDCI (−1 a 1)
              <input
                id="training-ndci"
                className="control"
                type="number"
                min={-1}
                max={1}
                step="any"
                value={ndci}
                onChange={(event) => setNdci(event.target.value)}
                required
              />
            </label>
            <label className="label" htmlFor="training-quality">
              Calidad de la observación
              <select
                id="training-quality"
                className="control"
                value={quality}
                onChange={(event) => setQuality(event.target.value as 'OPTIMA' | 'ACEPTABLE')}
              >
                <option value="ACEPTABLE">Aceptable</option>
                <option value="OPTIMA">Óptima</option>
              </select>
            </label>
          </div>
          {stationsError && (
            <p className="card-note" role="alert">
              {stationsError}
            </p>
          )}
          {error && (
            <p className="status-banner danger" role="alert">
              {error}
            </p>
          )}
          {success && (
            <p className="status-banner success" role="status">
              {success}
            </p>
          )}
          <div className="head-actions" style={{ justifyContent: 'flex-end' }}>
            <button type="submit" className="btn btn-primary" disabled={!isValid || isSaving}>
              {isSaving ? 'Guardando...' : 'Guardar muestra y NDCI'}
            </button>
          </div>
        </form>
      )}
    </div>
  );
}
