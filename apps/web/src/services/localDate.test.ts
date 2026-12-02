import { describe, expect, it } from 'vitest';
import { localDateIso, sampleDateForScene } from './localDate';

describe('localDateIso', () => {
  it('usa la fecha local y no la UTC', () => {
    // 23:30 local del 2 de diciembre: en UTC (Chile, UTC−3) ya sería el 3.
    expect(localDateIso(new Date(2026, 11, 2, 23, 30))).toBe('2026-12-02');
    expect(localDateIso(new Date(2026, 0, 5, 0, 10))).toBe('2026-01-05');
  });
});

describe('sampleDateForScene', () => {
  it('fecha la muestra a mediodía UTC del día de captura', () => {
    expect(sampleDateForScene('2026-11-02', new Date('2026-12-02T15:00:00Z'))).toBe(
      '2026-11-02T12:00:00Z',
    );
  });

  it('si el mediodía todavía no llega, usa la hora actual (la API rechaza fechas futuras)', () => {
    const now = new Date('2026-12-02T08:30:00Z'); // 05:30 en Chile
    expect(sampleDateForScene('2026-12-02', now)).toBe('2026-12-02T08:30:00.000Z');
  });
});
