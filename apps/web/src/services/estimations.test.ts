import { describe, expect, it } from 'vitest';
import { buildEstimationDetail } from './estimations';
import type { JobStatusResponse } from './executions';

function buildJob(
  result: Record<string, unknown> | null,
  overrides: Partial<JobStatusResponse> = {}
): JobStatusResponse {
  return {
    job_id: 'job-estimation-1',
    job_type: 'estimation',
    status: 'completed',
    config: null,
    result,
    dataset_version_id: null,
    model_version_id: null,
    requested_by: 'user-1',
    error_message: null,
    created_at: '2026-11-25T10:00:00Z',
    started_at: '2026-11-25T10:00:01Z',
    completed_at: '2026-11-25T10:00:02Z',
    updated_at: null,
    ...overrides,
  };
}

describe('buildEstimationDetail', () => {
  it('no promueve el primer punto a valor global en estimaciones multipunto', () => {
    const detail = buildEstimationDetail(
      buildJob({
        points: [
          { point_id: 'p1', predicted_value: 4.2, unit: 'ug/L' },
          { point_id: 'p2', predicted_value: 5.7, unit: 'ug/L' },
        ],
      })
    );

    expect(detail.value).toBeNull();
    expect(detail.unit).toBe('ug/L');
  });

  it('no fabrica una unidad cuando la API no la informa', () => {
    const detail = buildEstimationDetail(
      buildJob({
        points: [
          { point_id: 'p1', predicted_value: 4.2 },
          { point_id: 'p2', predicted_value: 5.7 },
        ],
      })
    );

    expect(detail.value).toBeNull();
    expect(detail.unit).toBeNull();
  });

  it('usa el valor y la unidad del único punto informado', () => {
    const detail = buildEstimationDetail(
      buildJob({
        points: [{ point_id: 'p1', predicted_value: 4.2, unit: 'mg/L' }],
      })
    );

    expect(detail.value).toBe(4.2);
    expect(detail.unit).toBe('mg/L');
  });

  it('prioriza model_name, expone sceneIdentifier y la fecha de adquisición', () => {
    const detail = buildEstimationDetail(
      buildJob(
        {
          model: 'legacy-model',
          model_name: 'random_forest',
          scene_identifier: 'escena-sintetica-42',
          acquisition_date: '2026-11-20T00:00:00Z',
          estimated_value: 7.89,
          unit: 'ug/L',
        },
        { config: { model_id: 'model-config' } }
      )
    );

    expect(detail.model).toBe('random_forest');
    expect(detail.sceneIdentifier).toBe('escena-sintetica-42');
    expect(detail.acquisitionDate).toBe('2026-11-20T00:00:00Z');
    expect(detail.value).toBe(7.89);
    expect(detail.unit).toBe('ug/L');
  });

  it('normaliza advertencias y límites de uso, y omite textos vacíos', () => {
    const detail = buildEstimationDetail(
      buildJob({
        warnings: ['  Advertencia uno  ', '', '   '],
        usage_limits: [' No usar como alerta sanitaria. ', ''],
      })
    );

    expect(detail.warnings).toEqual(['Advertencia uno']);
    expect(detail.usageLimits).toEqual(['No usar como alerta sanitaria.']);
  });

  it('expone la incertidumbre y sus métricas sin inventar valores', () => {
    const detail = buildEstimationDetail(
      buildJob({
        estimated_value: 7.89,
        unit: 'ug/L',
        uncertainty: {
          lower: 6.5,
          upper: 9.2,
          calibrated: true,
          unit: 'ug/L',
        },
        metrics: { mae: 0.4, rmse: 0.6 },
      })
    );

    expect(detail.uncertainty).toEqual({
      calibrated: true,
      lower: 6.5,
      upper: 9.2,
      value: null,
      unit: 'ug/L',
      mae: 0.4,
      rmse: 0.6,
    });
  });

  it('mantiene la unidad nula cuando no hay valor ni unidad en la API', () => {
    const detail = buildEstimationDetail(buildJob({}));

    expect(detail.value).toBeNull();
    expect(detail.unit).toBeNull();
    expect(detail.sceneIdentifier).toBeNull();
    expect(detail.usageLimits).toEqual([]);
  });
});
