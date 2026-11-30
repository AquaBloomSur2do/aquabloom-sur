/**
 * Formateo de medidas científicas (S3-38 / AQU-471).
 *
 * Distingue de forma explícita:
 * - `zero`: medición válida igual a cero (incluye `-0`, normalizado a `0`).
 * - `missing`: dato ausente (`null`, `undefined`, texto vacío o campo omitido).
 * - `invalid`: valor no representable (`NaN`, `±Infinity`, texto no numérico,
 *   booleanos, objetos u otros formatos corruptos).
 *
 * La unidad y la precisión solo se toman de lo que entrega la API: nunca se
 * inventa una unidad por defecto.
 */

export type MeasurementStatus = 'valid' | 'zero' | 'missing' | 'invalid';

export interface MeasurementFormatOptions {
  /** Unidad informada por la API (por ejemplo `ug/L`). */
  unit?: unknown;
  /** Cantidad de decimales informada por la API (entero entre 0 y 10). */
  precision?: unknown;
}

export interface FormattedMeasurement {
  status: MeasurementStatus;
  /** Valor numérico normalizado; `null` si es ausente o inválido. */
  value: number | null;
  /** Texto del valor (sin unidad) o etiqueta del estado ausente/inválido. */
  text: string;
  /** Unidad informada por la API, o `null` si no fue informada. */
  unit: string | null;
  /** Texto de unidad listo para mostrar. */
  unitText: string;
  /** Texto completo (valor + unidad) apto para lectores de pantalla y exportes. */
  label: string;
}

export const MISSING_MEASUREMENT_LABEL = 'No informado por la API';
export const INVALID_MEASUREMENT_LABEL = 'Valor inválido';
export const MISSING_UNIT_LABEL = 'Unidad no informada por la API';

/** Precisión por defecto controlada cuando la API no informa una. */
export const DEFAULT_DECIMALS = 4;
const MAX_DECIMALS = 10;

const NUMERIC_TEXT_PATTERN = /^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$/;

export function resolveUnit(...candidates: unknown[]): string | null {
  for (const candidate of candidates) {
    if (typeof candidate === 'string' && candidate.trim().length > 0) {
      return candidate.trim();
    }
  }
  return null;
}

export function resolvePrecision(...candidates: unknown[]): number | null {
  for (const candidate of candidates) {
    if (
      typeof candidate === 'number' &&
      Number.isInteger(candidate) &&
      candidate >= 0 &&
      candidate <= MAX_DECIMALS
    ) {
      return candidate;
    }
  }
  return null;
}

type ParsedValue =
  | { kind: 'missing' }
  | { kind: 'invalid' }
  | { kind: 'number'; value: number };

function parseRawValue(raw: unknown): ParsedValue {
  if (raw === null || raw === undefined) return { kind: 'missing' };
  if (typeof raw === 'number') {
    return Number.isFinite(raw)
      ? { kind: 'number', value: raw }
      : { kind: 'invalid' };
  }
  if (typeof raw === 'string') {
    const trimmed = raw.trim();
    if (trimmed.length === 0) return { kind: 'missing' };
    if (!NUMERIC_TEXT_PATTERN.test(trimmed)) return { kind: 'invalid' };
    const parsed = Number(trimmed);
    return Number.isFinite(parsed)
      ? { kind: 'number', value: parsed }
      : { kind: 'invalid' };
  }
  return { kind: 'invalid' };
}

function formatNumber(value: number, precision: number | null): string {
  const formatted =
    precision !== null
      ? value.toFixed(precision)
      : Number.isInteger(value)
        ? String(value)
        : value.toFixed(DEFAULT_DECIMALS);
  // Evita mostrar "-0" o "-0.00" cuando el redondeo deja un cero negativo.
  return /^-0(\.0+)?$/.test(formatted) ? formatted.slice(1) : formatted;
}

export function formatScientificMeasurement(
  raw: unknown,
  options: MeasurementFormatOptions = {}
): FormattedMeasurement {
  const unit = resolveUnit(options.unit);
  const precision = resolvePrecision(options.precision);
  const unitText = unit ?? MISSING_UNIT_LABEL;
  const parsed = parseRawValue(raw);

  if (parsed.kind === 'missing') {
    return {
      status: 'missing',
      value: null,
      text: MISSING_MEASUREMENT_LABEL,
      unit,
      unitText,
      label: MISSING_MEASUREMENT_LABEL,
    };
  }

  if (parsed.kind === 'invalid') {
    return {
      status: 'invalid',
      value: null,
      text: INVALID_MEASUREMENT_LABEL,
      unit,
      unitText,
      label: INVALID_MEASUREMENT_LABEL,
    };
  }

  const value = parsed.value === 0 ? 0 : parsed.value;
  const text = formatNumber(value, precision);
  return {
    status: value === 0 ? 'zero' : 'valid',
    value,
    text,
    unit,
    unitText,
    label: unit ? `${text} ${unit}` : `${text} (${MISSING_UNIT_LABEL})`,
  };
}

/**
 * Formatea conteos (por ejemplo tamaños de muestra): deben ser enteros no
 * negativos. Distingue igualmente cero, ausente e inválido.
 */
export function formatCount(raw: unknown): FormattedMeasurement {
  const measurement = formatScientificMeasurement(raw, { precision: 0 });
  if (
    measurement.value !== null &&
    (!Number.isInteger(measurement.value) || measurement.value < 0)
  ) {
    return {
      ...measurement,
      status: 'invalid',
      value: null,
      text: INVALID_MEASUREMENT_LABEL,
      label: INVALID_MEASUREMENT_LABEL,
    };
  }
  return { ...measurement, label: measurement.text };
}
