import { describe, expect, it } from 'vitest';
import type { JobStatusResponse } from './executions';
import {
  buildPilotReportFilename,
  buildPilotReportMarkdown,
} from './pilotReportMarkdown';

function makeBaseJob(overrides: Partial<JobStatusResponse> = {}): JobStatusResponse {
  return {
    job_id: 'job-pilot-001',
    job_type: 'training',
    status: 'completed',
    config: { dataset_id: 'ds-1', version_id: 'ver-1' },
    result: {
      pilot_report: {
        method: {
          model: 'baseline',
          strategy: 'mean_clorofila_a',
          target_variable: 'clorofila_a',
          split_strategy: 'sequential',
          split_ratio: 0.8,
          configuration: { epochs: 10 },
          code_version: 'abc1234',
          environment: 'staging',
        },
        results: {
          prediction_value: 14.5,
          predictions: [14.5, 14.5],
          unit: 'ug/L',
          metrics: {
            mae: 1.25,
            rmse: 2.1,
          },
          train_sample_count: 8,
          validation_sample_count: 2,
        },
        limitations: ['Muestra piloto en Lago Panguipulli; interpretar con cautela.'],
        provenance: {
          dataset_id: 'ds-panguipulli-01',
          dataset_version_id: 'ver-2026-1',
          model_version_id: 'mod-ver-01',
          manifest: {
            manifest_checksum: 'a'.repeat(64),
            storage_path: 'https://example.org/manifests/pilot-01.json',
            sources: ['sentinel-2:S2A_MSIL2A_20261120'],
          },
        },
      },
      provenance: {
        dataset_id: 'ds-panguipulli-01',
        version_id: 'ver-2026-1',
        version_number: '1',
        manifest_checksum: 'a'.repeat(64),
        origin: 'real',
        sources: [
          {
            id: 'source-sentinel-2',
            source_name: 'Sentinel-2 scene source',
            checksum: 'c'.repeat(64),
            is_synthetic: false,
            is_experimental: false,
          },
        ],
        pilot_fixture: {
          scene_identifier: 'scene-panguipulli-01',
        },
      },
    },
    dataset_version_id: 'ver-2026-1',
    model_version_id: 'mod-ver-01',
    requested_by: 'user-1',
    error_message: null,
    created_at: '2026-11-29T00:00:00Z',
    started_at: '2026-11-29T00:00:01Z',
    completed_at: '2026-11-29T00:00:02Z',
    updated_at: null,
    ...overrides,
  };
}

describe('pilotReportMarkdown', () => {
  it('genera Markdown autocontenido con secciones, unidades y enlaces de procedencia', () => {
    const job = makeBaseJob();
    const md = buildPilotReportMarkdown(job);

    expect(md).toContain('# Informe Piloto');
    expect(md).toContain('**ID de ejecución (execution_job_id):** job-pilot-001');
    expect(md).toContain('## Método');
    expect(md).toContain('## Resultados');
    expect(md).toContain('## Limitaciones');
    expect(md).toContain('## Procedencia');

    expect(md).toContain('14.5000 ug/L');
    expect(md).toContain('1.2500 ug/L');
    expect(md).toContain('2.1000 ug/L');
    expect(md).toContain('ds-panguipulli-01');
    expect(md).toContain('ver-2026-1');
    expect(md).toContain('mod-ver-01');
    expect(md).toContain('a'.repeat(64));
    expect(md).toContain('source-sentinel-2');
    expect(md).toContain('Sentinel-2 scene source');
    expect(md).toContain('c'.repeat(64));
    expect(md).toContain('scene-panguipulli-01');
    expect(md).toContain('https://example.org/manifests/pilot-01.json');
    expect(md).toContain(
      '**Enlace / ruta de manifiesto:** [https://example.org/manifests/pilot-01.json](https://example.org/manifests/pilot-01.json)'
    );
    expect(buildPilotReportFilename(job)).toBe('informe-piloto-job-pilot-001.md');
  });

  it('marca explícitamente vínculos y referencias ausentes como Enlace no informado', () => {
    const job = makeBaseJob({
      result: {
        pilot_report: {
          method: {
            model: 'baseline',
            strategy: 'mean_clorofila_a',
            target_variable: 'clorofila_a',
            split_strategy: 'sequential',
            split_ratio: 0.8,
            configuration: {},
            code_version: 'dev',
            environment: 'test',
          },
          results: {
            prediction_value: 5,
            predictions: [5],
            unit: 'ug/L',
            metrics: { mae: 0, rmse: 0 },
            train_sample_count: 4,
            validation_sample_count: 1,
          },
          limitations: ['Sin observaciones de campo independientes.'],
          provenance: {
            dataset_id: null,
            dataset_version_id: 'ver-only-01',
            model_version_id: null,
            manifest: {
              manifest_checksum: 'b'.repeat(64),
              storage_path: null,
              sources: [],
            },
          },
        },
      },
    });

    const md = buildPilotReportMarkdown(job);
    expect(md).toContain('Enlace no informado');
    expect(md).toContain('5 ug/L');
    expect(md).toContain('**ID / referencia de escena:** No informada');
  });

  it('no inventa unidad y distingue cero, ausente e inválido en el informe', () => {
    const base = makeBaseJob();
    const report = base.result!.pilot_report!;
    const job = makeBaseJob({
      result: {
        ...base.result,
        pilot_report: {
          ...report,
          results: {
            ...report.results,
            unit: '' as string,
            prediction_value: 0,
            predictions: [Number.NaN, null as unknown as number],
            metrics: { mae: 0, rmse: Number.POSITIVE_INFINITY },
          },
        },
      },
    });

    const md = buildPilotReportMarkdown(job);
    expect(md).not.toContain('ug/L');
    expect(md).toContain('**Unidad:** Unidad no informada por la API');
    expect(md).toContain(
      '**Valor de predicción:** 0 (Unidad no informada por la API)'
    );
    expect(md).toContain('**MAE:** 0 (Unidad no informada por la API)');
    expect(md).toContain('**RMSE:** Valor inválido');
    expect(md).toContain('Muestra 1: Valor inválido');
    expect(md).toContain('Muestra 2: No informado por la API');
  });

  it('usa la precisión del contrato para que el .md coincida con la ficha', () => {
    const base = makeBaseJob();
    const job = makeBaseJob({ result: { ...base.result, precision: 2 } });

    const md = buildPilotReportMarkdown(job);

    expect(md).toContain('**Valor de predicción:** 14.50 ug/L');
    expect(md).toContain('**MAE:** 1.25 ug/L');
    expect(md).toContain('**RMSE:** 2.10 ug/L');
    expect(md).toContain('Muestra 1: 14.50 ug/L');
    expect(md).toContain('**Muestras de entrenamiento:** 8');
  });

  it('no escribe null ni NaN cuando los conteos de muestras faltan o son inválidos', () => {
    const base = makeBaseJob();
    const report = base.result!.pilot_report!;
    const withCounts = (train: unknown, validation: unknown) =>
      buildPilotReportMarkdown(
        makeBaseJob({
          result: {
            ...base.result,
            pilot_report: {
              ...report,
              results: {
                ...report.results,
                train_sample_count: train as number,
                validation_sample_count: validation as number,
              },
            },
          },
        })
      );

    const missing = withCounts(null, undefined);
    expect(missing).toContain('**Muestras de entrenamiento:** No informado por la API');
    expect(missing).toContain('**Muestras de validación:** No informado por la API');

    const invalid = withCounts(Number.NaN, 2.5);
    expect(invalid).toContain('**Muestras de entrenamiento:** Valor inválido');
    expect(invalid).toContain('**Muestras de validación:** Valor inválido');

    const zero = withCounts(0, 3);
    expect(zero).toContain('**Muestras de entrenamiento:** 0');
    expect(zero).toContain('**Muestras de validación:** 3');

    for (const md of [missing, invalid, zero]) {
      expect(md).not.toMatch(/Muestras de (entrenamiento|validación):\*\* (null|undefined|NaN)/);
    }
  });
});
