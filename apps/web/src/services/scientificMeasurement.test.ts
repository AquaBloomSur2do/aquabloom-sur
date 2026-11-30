import { describe, expect, it } from 'vitest';
import {
  formatCount,
  formatScientificMeasurement,
  INVALID_MEASUREMENT_LABEL,
  MISSING_MEASUREMENT_LABEL,
  MISSING_UNIT_LABEL,
  resolvePrecision,
  resolveUnit,
} from './scientificMeasurement';

describe('formatScientificMeasurement', () => {
  it('usa la unidad y la precisión informadas por la API', () => {
    const result = formatScientificMeasurement(12.3456, {
      unit: ' ug/L ',
      precision: 2,
    });
    expect(result).toMatchObject({
      status: 'valid',
      value: 12.3456,
      text: '12.35',
      unit: 'ug/L',
      unitText: 'ug/L',
      label: '12.35 ug/L',
    });
  });

  it('aplica una precisión por defecto controlada si la API no la informa', () => {
    expect(formatScientificMeasurement(12.345, { unit: 'ug/L' }).text).toBe(
      '12.3450'
    );
    expect(formatScientificMeasurement(8, { unit: 'ug/L' }).text).toBe('8');
  });

  it('ignora precisiones fuera de contrato y usa el valor por defecto', () => {
    for (const precision of [-1, 1.5, 11, Number.NaN, '2', null]) {
      expect(formatScientificMeasurement(1.23456, { precision }).text).toBe(
        '1.2346'
      );
    }
  });

  it('no inventa unidad cuando la API no la informa', () => {
    const result = formatScientificMeasurement(3.5);
    expect(result.unit).toBeNull();
    expect(result.unitText).toBe(MISSING_UNIT_LABEL);
    expect(result.label).toBe(`3.5000 (${MISSING_UNIT_LABEL})`);
    expect(result.label).not.toMatch(/ug\/L|mg/);
  });

  it.each([0, 0.0, -0, '0', '0.0', ' -0 '])(
    'trata %p como medición válida en cero',
    (raw) => {
      const result = formatScientificMeasurement(raw, { unit: 'ug/L' });
      expect(result.status).toBe('zero');
      expect(result.value).toBe(0);
      expect(Object.is(result.value, -0)).toBe(false);
      expect(result.text).toBe('0');
      expect(result.label).toBe('0 ug/L');
    }
  );

  it('respeta la precisión informada también en el valor cero', () => {
    expect(
      formatScientificMeasurement(-0, { unit: 'ug/L', precision: 2 }).label
    ).toBe('0.00 ug/L');
  });

  it('no muestra cero negativo cuando el redondeo deja -0', () => {
    const result = formatScientificMeasurement(-0.0001, { precision: 2 });
    expect(result.status).toBe('valid');
    expect(result.text).toBe('0.00');
  });

  it.each([null, undefined, '', '   '])(
    'trata %p como dato ausente sin asignar cero',
    (raw) => {
      const result = formatScientificMeasurement(raw, { unit: 'ug/L' });
      expect(result.status).toBe('missing');
      expect(result.value).toBeNull();
      expect(result.text).toBe(MISSING_MEASUREMENT_LABEL);
      expect(result.text).not.toBe('0');
    }
  );

  it.each([
    Number.NaN,
    Number.POSITIVE_INFINITY,
    Number.NEGATIVE_INFINITY,
    'abc',
    '12,5',
    '1e999',
    'NaN',
    'Infinity',
    true,
    {},
    [],
  ])('trata %p como valor inválido', (raw) => {
    const result = formatScientificMeasurement(raw, { unit: 'ug/L' });
    expect(result.status).toBe('invalid');
    expect(result.value).toBeNull();
    expect(result.text).toBe(INVALID_MEASUREMENT_LABEL);
  });

  it('acepta números entregados como texto numérico', () => {
    expect(formatScientificMeasurement(' 4.5 ', { precision: 1 })).toMatchObject(
      { status: 'valid', value: 4.5, text: '4.5' }
    );
  });
});

describe('formatCount', () => {
  it('distingue cero, ausente e inválido en conteos', () => {
    expect(formatCount(0)).toMatchObject({ status: 'zero', text: '0' });
    expect(formatCount(8)).toMatchObject({ status: 'valid', text: '8' });
    expect(formatCount(undefined).text).toBe(MISSING_MEASUREMENT_LABEL);
    expect(formatCount(Number.NaN).text).toBe(INVALID_MEASUREMENT_LABEL);
    expect(formatCount(-1).text).toBe(INVALID_MEASUREMENT_LABEL);
    expect(formatCount(2.5).text).toBe(INVALID_MEASUREMENT_LABEL);
  });
});

describe('resolveUnit / resolvePrecision', () => {
  it('toma el primer candidato válido', () => {
    expect(resolveUnit(null, '  ', 'ug/L', 'mg/m3')).toBe('ug/L');
    expect(resolveUnit(undefined, '')).toBeNull();
    expect(resolvePrecision(null, 3, 2)).toBe(3);
    expect(resolvePrecision(undefined)).toBeNull();
  });
});
