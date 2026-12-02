/**
 * Fecha de hoy (YYYY-MM-DD) en la zona horaria del navegador.
 * `toISOString()` da la fecha UTC: en la noche de Chile ya es el día siguiente.
 */
export function localDateIso(date: Date = new Date()): string {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

/**
 * Fecha de la muestra: el día de la captura a mediodía UTC. Si esa hora todavía no
 * llega (escena de hoy, de madrugada en Chile), se usa la hora actual: la API
 * rechaza `collected_at` con más de 5 minutos en el futuro.
 */
export function sampleDateForScene(acquisitionDate: string, now: Date = new Date()): string {
  const noon = `${acquisitionDate}T12:00:00Z`;
  return new Date(noon).getTime() > now.getTime() ? now.toISOString() : noon;
}
