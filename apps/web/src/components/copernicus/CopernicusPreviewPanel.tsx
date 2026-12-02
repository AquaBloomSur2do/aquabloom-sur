import './copernicus.css';
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
} from 'react';
import {
  copernicusApi,
  describeCopernicusError,
  fetchPreviewImage,
} from '../../services/copernicus';
import { localDateIso } from '../../services/localDate';
import type {
  MapImageOverlay,
  PreviewKind,
  PreviewSceneList,
} from '../../types/copernicus';
import { daysBefore, formatDateTime } from './copernicusDates';

interface CopernicusPreviewPanelProps {
  lakeId: string;
  /** Imagen elegida para dibujar sobre el mapa (o `null` para quitarla). */
  onOverlayChange: (overlay: MapImageOverlay | null) => void;
}

const KIND_LABELS: Record<PreviewKind, string> = {
  true_color: 'Color real',
  ndci: 'NDCI (clorofila)',
};
const DEFAULT_OPACITY = 0.9;

/**
 * Vista Sentinel-2 L2A del lago desde Copernicus (`/satellite-preview/*`): busca las
 * pasadas del período y muestra la elegida sobre el mapa, en color real o NDCI.
 */
export function CopernicusPreviewPanel({
  lakeId,
  onOverlayChange,
}: CopernicusPreviewPanelProps) {
  const today = localDateIso();
  const [startDate, setStartDate] = useState(() => daysBefore(today, 13));
  const [endDate, setEndDate] = useState(today);
  const [result, setResult] = useState<PreviewSceneList | null>(null);
  const [isSearching, setIsSearching] = useState(false);
  const [searchError, setSearchError] = useState<string | null>(null);
  const [selectedSceneId, setSelectedSceneId] = useState<string | null>(null);
  const [kind, setKind] = useState<PreviewKind>('true_color');
  const [opacity, setOpacity] = useState(DEFAULT_OPACITY);
  const [imageUrl, setImageUrl] = useState<string | null>(null);
  const [isLoadingImage, setIsLoadingImage] = useState(false);
  const [imageError, setImageError] = useState<string | null>(null);
  const imageUrlRef = useRef<string | null>(null);
  const requestRef = useRef(0);

  const replaceImage = useCallback((next: string | null) => {
    if (imageUrlRef.current) URL.revokeObjectURL(imageUrlRef.current);
    imageUrlRef.current = next;
    setImageUrl(next);
  }, []);

  // Al salir de la página: se quita la capa del mapa y se libera la imagen.
  useEffect(
    () => () => {
      if (imageUrlRef.current) URL.revokeObjectURL(imageUrlRef.current);
      onOverlayChange(null);
    },
    [onOverlayChange]
  );

  useEffect(() => {
    if (imageUrl && result) {
      onOverlayChange({ url: imageUrl, bounds: result.bounds, opacity });
    } else {
      onOverlayChange(null);
    }
  }, [imageUrl, onOverlayChange, opacity, result]);

  const loadImage = async (sceneId: string, nextKind: PreviewKind) => {
    const requestId = ++requestRef.current;
    setSelectedSceneId(sceneId);
    setKind(nextKind);
    setIsLoadingImage(true);
    setImageError(null);
    try {
      const url = await fetchPreviewImage(lakeId, sceneId, nextKind);
      if (requestId !== requestRef.current) {
        URL.revokeObjectURL(url);
        return;
      }
      replaceImage(url);
    } catch (error) {
      if (requestId === requestRef.current) {
        replaceImage(null);
        setImageError(
          describeCopernicusError(
            error,
            'No se pudo obtener la imagen satelital.'
          )
        );
      }
    } finally {
      if (requestId === requestRef.current) setIsLoadingImage(false);
    }
  };

  const search = async (event: FormEvent) => {
    event.preventDefault();
    if (startDate > endDate) {
      setSearchError('La fecha inicial debe ser anterior o igual a la final.');
      return;
    }
    setIsSearching(true);
    setSearchError(null);
    requestRef.current += 1;
    setSelectedSceneId(null);
    replaceImage(null);
    setImageError(null);
    setIsLoadingImage(false);
    try {
      setResult(await copernicusApi.previewScenes(lakeId, startDate, endDate));
    } catch (error) {
      setResult(null);
      setSearchError(
        describeCopernicusError(
          error,
          'No se pudieron buscar escenas en Copernicus.'
        )
      );
    } finally {
      setIsSearching(false);
    }
  };

  const clearImage = () => {
    requestRef.current += 1;
    setSelectedSceneId(null);
    setIsLoadingImage(false);
    replaceImage(null);
  };

  return (
    <section className="card" aria-labelledby="copernicus-preview-title">
      <div className="card-head">
        <h2 id="copernicus-preview-title">Vista satelital (Copernicus)</h2>
        <span className="badge restricted">Sentinel-2 L2A</span>
      </div>
      <div className="card-body grid">
        <p className="lake-meta">
          Busca las pasadas de Sentinel-2 sobre el lago y muestra una sobre el
          mapa, en color real o con el índice NDCI (clorofila) sobre el agua.
        </p>
        <form className="grid grid-2" onSubmit={(event) => void search(event)}>
          <div className="field">
            <label htmlFor="copernicus-start" className="label">
              Desde
            </label>
            <input
              id="copernicus-start"
              type="date"
              className="control"
              required
              min="2017-03-28"
              max={endDate}
              value={startDate}
              onChange={(event) => setStartDate(event.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor="copernicus-end" className="label">
              Hasta
            </label>
            <input
              id="copernicus-end"
              type="date"
              className="control"
              required
              max={today}
              value={endDate}
              onChange={(event) => setEndDate(event.target.value)}
            />
          </div>
          <button
            type="submit"
            className="btn btn-primary"
            disabled={isSearching}
          >
            {isSearching ? 'Buscando en Copernicus...' : 'Buscar escenas'}
          </button>
        </form>
        <p className="card-note">Hasta 31 días por búsqueda.</p>

        {searchError && (
          <p className="status-banner danger" role="alert">
            {searchError}
          </p>
        )}

        {result && result.items.length === 0 && (
          <p className="lake-meta" role="status">
            Copernicus no tiene pasadas de Sentinel-2 sobre el lago en ese
            período.
          </p>
        )}

        {result && result.items.length > 0 && (
          <>
            <fieldset className="copernicus-kinds">
              <legend className="label">Vista</legend>
              {result.kinds.map((option) => (
                <label key={option} className="copernicus-kind">
                  <input
                    type="radio"
                    name="copernicus-kind"
                    value={option}
                    checked={kind === option}
                    onChange={() =>
                      selectedSceneId
                        ? void loadImage(selectedSceneId, option)
                        : setKind(option)
                    }
                  />
                  {KIND_LABELS[option] ?? option}
                </label>
              ))}
            </fieldset>

            <div
              className="copernicus-scene-list"
              role="list"
              aria-label="Escenas de Copernicus"
            >
              {result.items.map((scene) => {
                const isSelected = scene.scene_id === selectedSceneId;
                return (
                  <button
                    key={scene.scene_id}
                    type="button"
                    role="listitem"
                    className={`copernicus-scene${isSelected ? ' is-active' : ''}`}
                    aria-pressed={isSelected}
                    onClick={() => void loadImage(scene.scene_id, kind)}
                  >
                    <strong>{formatDateTime(scene.acquired_at)}</strong>
                    <span className="card-note">
                      {typeof scene.cloud_cover === 'number'
                        ? `Nubosidad de la escena: ${Math.round(scene.cloud_cover)}%`
                        : 'Nubosidad no informada'}
                    </span>
                    <span className="code-pill copernicus-scene__id">
                      {scene.scene_id}
                    </span>
                  </button>
                );
              })}
            </div>

            {isLoadingImage && (
              <p className="card-note" role="status">
                Generando la imagen en Copernicus...
              </p>
            )}
            {imageError && (
              <p className="status-banner danger" role="alert">
                {imageError}
              </p>
            )}

            {imageUrl && (
              <div className="copernicus-controls">
                <div className="field">
                  <label htmlFor="copernicus-opacity" className="label">
                    Opacidad de la imagen ({Math.round(opacity * 100)}%)
                  </label>
                  <input
                    id="copernicus-opacity"
                    type="range"
                    min={0.2}
                    max={1}
                    step={0.05}
                    value={opacity}
                    onChange={(event) => setOpacity(Number(event.target.value))}
                  />
                </div>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={clearImage}
                >
                  Quitar del mapa
                </button>
              </div>
            )}

            {imageUrl && kind === 'ndci' && (
              <div className="copernicus-legend" aria-label="Leyenda NDCI">
                <span className="label">NDCI</span>
                <div className="copernicus-legend__bar">
                  {result.ndci_legend.map((stop) => (
                    <span
                      key={stop.value}
                      style={{ background: stop.color }}
                      title={String(stop.value)}
                    />
                  ))}
                </div>
                <div className="copernicus-legend__labels">
                  <span>{result.ndci_legend[0]?.value}</span>
                  <span>más clorofila →</span>
                  <span>
                    {result.ndci_legend[result.ndci_legend.length - 1]?.value}
                  </span>
                </div>
              </div>
            )}

            <p className="card-note">{result.notice}</p>
          </>
        )}
      </div>
    </section>
  );
}
