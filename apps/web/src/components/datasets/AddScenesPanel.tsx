import { useState } from 'react';
import { datasetsApi, describeDatasetError } from '../../services/datasets';
import { LakeSceneSearch } from './LakeSceneSearch';
import { useLakeScenes } from './useLakeScenes';

/** Máximo de `candidate_ids` que acepta la API por envío. */
const MAX_SCENES_PER_REQUEST = 50;

interface AddScenesPanelProps {
  versionId: string;
  /** `scene_external_id` de las escenas que ya están en la versión. */
  existingSceneIdentifiers: Set<string>;
  onAdded: (message: string) => void | Promise<void>;
}

/** POST /datasets/versions/{id}/candidates con escenas de lagos de la organización. */
export function AddScenesPanel({
  versionId,
  existingSceneIdentifiers,
  onAdded,
}: AddScenesPanelProps) {
  const search = useLakeScenes();
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const toggle = (sceneId: string) =>
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(sceneId)) next.delete(sceneId);
      else if (next.size < MAX_SCENES_PER_REQUEST) next.add(sceneId);
      return next;
    });
  const isFull = selected.size >= MAX_SCENES_PER_REQUEST;

  const addable = search.scenes.filter(
    (scene) => !existingSceneIdentifiers.has(scene.scene_identifier),
  );

  const submit = async () => {
    const ids = [...selected];
    setIsSaving(true);
    setError(null);
    try {
      const result = await datasetsApi.addScenes(versionId, ids);
      setSelected(new Set());
      await onAdded(
        result.count === 1
          ? '1 escena agregada a la versión.'
          : `${result.count} escenas agregadas a la versión.`,
      );
    } catch (addError) {
      setError(describeDatasetError(addError, 'No se pudieron agregar las escenas.'));
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <div className="card-body dataset-panel">
      <p className="card-note">
        Solo se aceptan escenas de lagos activos de la organización del dataset (máximo{' '}
        {MAX_SCENES_PER_REQUEST} por envío).
      </p>
      <LakeSceneSearch state={search} idPrefix="add-scenes" />

      {search.hasSearched &&
        (search.scenes.length === 0 ? (
          <p className="subtitle" role="status">
            No hay escenas registradas en ese rango.
          </p>
        ) : (
          <fieldset className="dataset-scene-list">
            <legend className="label">
              Escenas encontradas ({search.scenes.length}
              {search.totalScenes > search.scenes.length ? ` de ${search.totalScenes}` : ''})
            </legend>
            {search.scenes.map((scene) => {
              const alreadyIn = existingSceneIdentifiers.has(scene.scene_identifier);
              return (
                <label key={scene.id} className="dataset-scene-option">
                  <input
                    type="checkbox"
                    checked={alreadyIn || selected.has(scene.id)}
                    disabled={alreadyIn || (isFull && !selected.has(scene.id))}
                    onChange={() => toggle(scene.id)}
                  />
                  <span className="code-pill">{scene.scene_identifier}</span>
                  <span className="card-note">
                    {scene.acquisition_date}
                    {alreadyIn ? ' · ya está en la versión' : ''}
                  </span>
                </label>
              );
            })}
            {isFull && (
              <p className="card-note" role="status">
                Llegaste al máximo de {MAX_SCENES_PER_REQUEST} escenas por envío. Agrega estas y
                luego marca las siguientes.
              </p>
            )}
          </fieldset>
        ))}

      {error && (
        <p className="status-banner danger" role="alert">
          {error}
        </p>
      )}

      {search.hasSearched && addable.length > 0 && (
        <div className="head-actions" style={{ justifyContent: 'flex-end' }}>
          <button
            type="button"
            className="btn btn-primary"
            disabled={selected.size === 0 || isSaving}
            onClick={() => void submit()}
          >
            {isSaving
              ? 'Agregando...'
              : `Agregar ${selected.size} ${selected.size === 1 ? 'escena' : 'escenas'}`}
          </button>
        </div>
      )}
    </div>
  );
}
