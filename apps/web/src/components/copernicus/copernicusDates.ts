/** Resta días a una fecha `YYYY-MM-DD` (sin depender de la zona horaria). */
export function daysBefore(isoDate: string, days: number): string {
  const [year, month, day] = isoDate.split('-').map(Number);
  const date = new Date(Date.UTC(year, month - 1, day - days));
  return date.toISOString().slice(0, 10);
}

/** Fecha y hora local legible (es-CL) de un instante ISO. */
export function formatDateTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString('es-CL', {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

/** Fecha legible (es-CL) de un `YYYY-MM-DD`. */
export function formatDate(isoDate: string): string {
  const [year, month, day] = isoDate.split('-').map(Number);
  if (!year || !month || !day) return isoDate;
  return new Date(year, month - 1, day).toLocaleDateString('es-CL', {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
  });
}

/** `S2C_MSIL2A_…_T18HYB_….SAFE` → `S2C · T18HYB`; el ID completo va en el `title`. */
export function shortSceneId(sceneId: string): string {
  const parts = sceneId.split('_');
  return parts.length >= 6 ? `${parts[0]} · ${parts[5]}` : sceneId;
}
