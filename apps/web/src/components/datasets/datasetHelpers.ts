import type { DatasetDecision, DatasetSceneMembership, DatasetVersionState } from '../../types/dataset';

export interface ReviewSummary {
  total: number;
  undecided: number;
  accepted: number;
  rejected: number;
}

export const STATE_LABELS: Record<DatasetVersionState, string> = {
  DRAFT: 'Borrador',
  IN_REVIEW: 'En revisión',
  APPROVED: 'Aprobada',
  PUBLISHED: 'Publicada',
  ARCHIVED: 'Archivada',
};

/** La API cuenta la ÚLTIMA decisión de cada escena (por fecha y luego id). */
export function latestDecision(membership: DatasetSceneMembership): DatasetDecision | null {
  return (
    [...membership.decisions].sort((a, b) =>
      b.decided_at === a.decided_at
        ? b.id.localeCompare(a.id)
        : b.decided_at.localeCompare(a.decided_at),
    )[0] ?? null
  );
}

/** Motivo por el que la API respondería 409 al aprobar (`_require_review_complete`). */
export function approvalBlocker(summary: ReviewSummary): string | null {
  if (summary.total === 0) return 'Agrega al menos una escena antes de aprobar.';
  if (summary.undecided > 0) {
    return `Falta decidir ${summary.undecided} ${summary.undecided === 1 ? 'escena' : 'escenas'}.`;
  }
  if (summary.accepted === 0) return 'Acepta al menos una escena para aprobar.';
  return null;
}
