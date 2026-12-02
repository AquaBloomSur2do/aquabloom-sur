import { useState, type FormEvent } from 'react';
import { datasetsApi, describeDatasetError } from '../../services/datasets';
import { latestDecision } from './datasetHelpers';
import type {
  DatasetDecision,
  DatasetDecisionValue,
  DatasetSceneMembership,
} from '../../types/dataset';

interface SceneReviewTableProps {
  memberships: DatasetSceneMembership[];
  canDecide: boolean;
  lockedReason: string | null;
  onDecided: (message: string) => void | Promise<void>;
}

const formatDateTime = (value: string): string => {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleString('es-CL', { dateStyle: 'medium', timeStyle: 'short' });
};

function DecisionBadge({ decision }: { decision: DatasetDecision | null }) {
  if (!decision) {
    return <span className="badge review">Sin decisión</span>;
  }
  return decision.decision === 'accepted' ? (
    <span className="badge validated">
      <span aria-hidden="true">✓</span> Aceptada
    </span>
  ) : (
    <span className="badge restricted">
      <span aria-hidden="true">✕</span> Rechazada
    </span>
  );
}

function DecisionForm({
  membership,
  onDecided,
}: {
  membership: DatasetSceneMembership;
  onDecided: SceneReviewTableProps['onDecided'];
}) {
  const [decision, setDecision] = useState<DatasetDecisionValue>('accepted');
  const [reason, setReason] = useState('');
  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const sceneId = membership.scene_external_id;

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setIsSaving(true);
    setError(null);
    try {
      await datasetsApi.decide(membership.id, decision, reason.trim());
      setReason('');
      await onDecided(
        `Escena ${sceneId} ${decision === 'accepted' ? 'aceptada' : 'rechazada'}.`,
      );
    } catch (decideError) {
      setError(describeDatasetError(decideError, 'No se pudo guardar la decisión.'));
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <form className="dataset-decision" onSubmit={(event) => void submit(event)}>
      <select
        className="control"
        aria-label={`Decisión para ${sceneId}`}
        value={decision}
        onChange={(event) => setDecision(event.target.value as DatasetDecisionValue)}
      >
        <option value="accepted">Aceptar</option>
        <option value="rejected">Rechazar</option>
      </select>
      <input
        className="control"
        aria-label={`Motivo para ${sceneId}`}
        placeholder="Motivo (obligatorio)"
        value={reason}
        maxLength={2000}
        onChange={(event) => setReason(event.target.value)}
        required
      />
      <button
        type="submit"
        className="btn btn-primary btn-sm"
        disabled={isSaving || reason.trim() === ''}
      >
        {isSaving ? 'Guardando...' : 'Guardar'}
      </button>
      {error && (
        <p className="card-note dataset-decision__error" role="alert">
          {error}
        </p>
      )}
    </form>
  );
}

export function SceneReviewTable({
  memberships,
  canDecide,
  lockedReason,
  onDecided,
}: SceneReviewTableProps) {
  if (memberships.length === 0) {
    return (
      <div className="card-body">
        <p className="subtitle">
          La versión todavía no tiene escenas. Agrégalas desde “Agregar escenas”.
        </p>
      </div>
    );
  }

  const showForm = canDecide && !lockedReason;

  return (
    <>
      {lockedReason && (
        <p className="card-note dataset-table-note" role="note">
          {lockedReason}
        </p>
      )}
      <div className="table-wrap">
        <table aria-label="Escenas de la versión">
          <thead>
            <tr>
              <th>Escena</th>
              <th>Proveedor</th>
              <th>Decisión vigente</th>
              <th>Motivo</th>
              {showForm && <th>Registrar decisión</th>}
            </tr>
          </thead>
          <tbody>
            {memberships.map((membership) => {
              const current = latestDecision(membership);
              return (
                <tr key={membership.id}>
                  <td>
                    <span className="code-pill">{membership.scene_external_id}</span>
                    <div className="card-note">Agregada {formatDateTime(membership.added_at)}</div>
                  </td>
                  <td>{membership.scene_provider}</td>
                  <td>
                    <DecisionBadge decision={current} />
                    {current && (
                      <div className="card-note">
                        {formatDateTime(current.decided_at)}
                        {membership.decisions.length > 1 &&
                          ` · ${membership.decisions.length} decisiones`}
                      </div>
                    )}
                  </td>
                  <td>{current?.reason ?? '—'}</td>
                  {showForm && (
                    <td>
                      <DecisionForm membership={membership} onDecided={onDecided} />
                    </td>
                  )}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </>
  );
}
