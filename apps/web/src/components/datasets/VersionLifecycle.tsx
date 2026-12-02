import { useState } from 'react';
import {
  ALLOWED_TRANSITIONS,
  datasetsApi,
  describeDatasetError,
} from '../../services/datasets';
import type { DatasetVersionState } from '../../types/dataset';
import { approvalBlocker, type ReviewSummary } from './datasetHelpers';

interface VersionLifecycleProps {
  versionId: string;
  state: DatasetVersionState;
  summary: ReviewSummary;
  canApprove: boolean;
  onChanged: (message: string) => void | Promise<void>;
}

const STEPS: Array<{ state: DatasetVersionState; label: string }> = [
  { state: 'DRAFT', label: 'Borrador' },
  { state: 'IN_REVIEW', label: 'En revisión' },
  { state: 'APPROVED', label: 'Aprobada' },
  { state: 'PUBLISHED', label: 'Publicada' },
];

const ACTION_LABELS: Record<DatasetVersionState, string> = {
  IN_REVIEW: 'Enviar a revisión',
  APPROVED: 'Aprobar versión',
  PUBLISHED: 'Publicar versión',
  DRAFT: 'Devolver a borrador',
  ARCHIVED: 'Archivar',
};

const SUCCESS_MESSAGES: Record<DatasetVersionState, string> = {
  IN_REVIEW: 'La versión quedó en revisión.',
  APPROVED: 'Versión aprobada. Ya se puede publicar.',
  PUBLISHED: 'Versión publicada. Se generó el CSV de entrenamiento.',
  DRAFT: 'La versión volvió a borrador.',
  ARCHIVED: 'La versión quedó archivada.',
};

export function VersionLifecycle({
  versionId,
  state,
  summary,
  canApprove,
  onChanged,
}: VersionLifecycleProps) {
  const [pending, setPending] = useState<DatasetVersionState | null>(null);
  const [error, setError] = useState<string | null>(null);

  const currentIndex = STEPS.findIndex((step) => step.state === state);
  const blocker = approvalBlocker(summary);
  const transitions = ALLOWED_TRANSITIONS[state];

  const run = async (target: DatasetVersionState) => {
    if (
      target === 'ARCHIVED' &&
      !window.confirm('Archivar la versión es definitivo: no se puede volver a editar ni publicar. ¿Continuar?')
    ) {
      return;
    }
    setPending(target);
    setError(null);
    try {
      await datasetsApi.changeState(versionId, target);
      await onChanged(SUCCESS_MESSAGES[target]);
    } catch (changeError) {
      setError(describeDatasetError(changeError, 'No se pudo cambiar el estado.'));
    } finally {
      setPending(null);
    }
  };

  return (
    <div className="dataset-lifecycle">
      <ol className="dataset-steps" aria-label="Ciclo de vida de la versión">
        {STEPS.map((step, index) => {
          const status =
            state === 'ARCHIVED'
              ? 'is-archived'
              : index < currentIndex
                ? 'is-done'
                : index === currentIndex
                  ? 'is-current'
                  : '';
          return (
            <li
              key={step.state}
              className={`dataset-step ${status}`}
              aria-current={index === currentIndex ? 'step' : undefined}
            >
              <span className="dataset-step__dot" aria-hidden="true">
                {index < currentIndex ? '✓' : index + 1}
              </span>
              {step.label}
            </li>
          );
        })}
      </ol>

      {state === 'ARCHIVED' && (
        <p className="status-banner warning" role="status">
          Versión archivada: queda solo para consulta.
        </p>
      )}

      {canApprove ? (
        transitions.length > 0 && (
          <div className="dataset-actions" role="group" aria-label="Acciones de la versión">
            {transitions.map((target) => {
              const isApprove = target === 'APPROVED';
              const disabled = pending !== null || (isApprove && blocker !== null);
              return (
                <button
                  key={target}
                  type="button"
                  className={`btn btn-sm ${
                    target === 'ARCHIVED'
                      ? 'btn-danger'
                      : target === 'DRAFT'
                        ? 'btn-secondary'
                        : 'btn-primary'
                  }`}
                  disabled={disabled}
                  title={isApprove && blocker ? blocker : undefined}
                  onClick={() => void run(target)}
                >
                  {pending === target ? 'Guardando...' : ACTION_LABELS[target]}
                </button>
              );
            })}
          </div>
        )
      ) : (
        <p className="card-note">
          Solo un administrador o supervisor de la organización puede cambiar el estado.
        </p>
      )}

      {canApprove && transitions.includes('APPROVED') && blocker && (
        <p className="card-note" role="note">
          Para aprobar: {blocker}
        </p>
      )}
      {error && (
        <p className="status-banner danger" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
