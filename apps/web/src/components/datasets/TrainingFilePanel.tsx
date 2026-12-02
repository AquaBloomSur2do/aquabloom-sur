import { useEffect, useState } from 'react';
import { ApiError } from '../../services/apiClient';
import {
  datasetsApi,
  describeDatasetError,
  downloadTrainingFile,
} from '../../services/datasets';
import type { TrainingFileManifest } from '../../types/dataset';

interface TrainingFilePanelProps {
  versionId: string;
  datasetName: string;
  versionNumber: number;
}

/** GET /datasets/versions/{id}/training-file y su descarga (solo PUBLISHED). */
export function TrainingFilePanel({ versionId, datasetName, versionNumber }: TrainingFilePanelProps) {
  const [manifest, setManifest] = useState<TrainingFileManifest | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [isDownloading, setIsDownloading] = useState(false);
  const [downloadError, setDownloadError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    datasetsApi
      .trainingFile(versionId)
      .then((result) => {
        if (active) setManifest(result);
      })
      .catch((loadError: unknown) => {
        if (!active) return;
        setError(
          loadError instanceof ApiError && loadError.status === 404
            ? 'La versión publicada todavía no tiene CSV de entrenamiento.'
            : describeDatasetError(loadError, 'No se pudo consultar el CSV de entrenamiento.'),
        );
      })
      .finally(() => {
        if (active) setIsLoading(false);
      });
    return () => {
      active = false;
    };
  }, [versionId]);

  const download = async () => {
    if (!manifest) return;
    setIsDownloading(true);
    setDownloadError(null);
    try {
      const slug = datasetName
        .normalize('NFD')
        .replace(/[̀-ͯ]/g, '')
        .replace(/[^a-zA-Z0-9]+/g, '-')
        .replace(/^-|-$/g, '')
        .toLowerCase();
      await downloadTrainingFile(manifest.download_url, `${slug || 'dataset'}-v${versionNumber}.csv`);
    } catch (downloadFailure) {
      setDownloadError(describeDatasetError(downloadFailure, 'No se pudo descargar el CSV.'));
    } finally {
      setIsDownloading(false);
    }
  };

  if (isLoading) {
    return (
      <div className="card-body">
        <p className="subtitle" role="status">
          Consultando CSV de entrenamiento...
        </p>
      </div>
    );
  }

  if (error || !manifest) {
    return (
      <div className="card-body">
        <p className="status-banner danger" role="alert">
          {error ?? 'No se pudo consultar el CSV de entrenamiento.'}
        </p>
      </div>
    );
  }

  return (
    <div className="card-body dataset-panel">
      <dl className="dataset-facts">
        <div>
          <dt>Columnas</dt>
          <dd>
            {manifest.variables.map((variable) => (
              <span key={variable} className="code-pill">
                {variable}
              </span>
            ))}
          </dd>
        </div>
        <div>
          <dt>Fuentes</dt>
          <dd>
            {manifest.sources.length === 0
              ? 'Sin filas: ninguna escena aceptada tenía NDCI y clorofila-a.'
              : `${manifest.sources.length} ${manifest.sources.length === 1 ? 'escena' : 'escenas'}`}
          </dd>
        </div>
        <div>
          <dt>SHA-256</dt>
          <dd>
            <code className="dataset-hash">{manifest.checksum}</code>
          </dd>
        </div>
        <div>
          <dt>Origen de los datos</dt>
          <dd>
            {manifest.is_synthetic ? 'Sintéticos' : 'Reales'}
            {manifest.is_experimental ? ' · experimental' : ''}
          </dd>
        </div>
      </dl>

      {manifest.sources.length > 0 && (
        <details>
          <summary className="card-note">Ver escenas incluidas</summary>
          <ul className="dataset-sources">
            {manifest.sources.map((source) => (
              <li key={source}>
                <span className="code-pill">{source}</span>
              </li>
            ))}
          </ul>
        </details>
      )}

      {downloadError && (
        <p className="status-banner danger" role="alert">
          {downloadError}
        </p>
      )}
      <div className="head-actions">
        <button
          type="button"
          className="btn btn-primary"
          disabled={isDownloading}
          onClick={() => void download()}
        >
          {isDownloading ? 'Descargando...' : 'Descargar CSV de entrenamiento'}
        </button>
      </div>
      <p className="card-note">
        Este archivo es el que usa el motor científico para entrenar. Lanzar el
        entrenamiento desde la web queda pendiente: el motor científico todavía no está
        disponible en producción.
      </p>
    </div>
  );
}
