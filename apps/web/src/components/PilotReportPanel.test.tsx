import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { SavedPilotReport } from '../services/pilotReports';
import { PilotReportPanel } from './PilotReportPanel';

function buildSavedReport(
  overrides: Partial<SavedPilotReport> = {},
): SavedPilotReport {
  return {
    report_id: '44444444-4444-4444-8444-444444444444',
    job_id: '11111111-1111-4111-8111-111111111111',
    organization_id: 'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
    dataset_version_id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
    model_version_id: '55555555-5555-4555-8555-555555555555',
    title: 'Informe Piloto Lago Panguipulli',
    created_by: 'cccccccc-cccc-4ccc-8ccc-cccccccccccc',
    created_at: '2026-11-28T10:00:00Z',
    updated_at: null,
    report: {
      job_type: 'training',
      status: 'completed',
      generated_at: '2026-11-28T10:00:00Z',
      method: {
        model: 'baseline',
        strategy: 'mean_clorofila_a',
        target_variable: 'clorofila_a',
        split_strategy: 'sequential',
        split_ratio: 0.8,
        code_version: '0.3.0',
        environment: 'staging',
      },
      results: {
        prediction_value: 14.25,
        unit: 'ug/L',
        predictions: [14.25],
        metrics: {
          mae: 1.125,
          rmse: 1.875,
        },
        train_sample_count: 16,
        validation_sample_count: 4,
      },
      limitations: [
        'Resultado experimental preliminar; clorofila-a no confirma toxicidad.',
      ],
      provenance: {
        dataset_id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
        dataset_version_id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
        scene_id: '33333333-3333-4333-8333-333333333333',
        scene_identifier: 'S2A_MSIL2A_20261120_PANGUIPULLI',
        model_version_id: '55555555-5555-4555-8555-555555555555',
        execution_job_id: '11111111-1111-4111-8111-111111111111',
        manifest: {
          manifest_checksum: 'a'.repeat(64),
          storage_path: 'datasets/panguipulli/v1/manifest.json',
          sources: [
            {
              id: 'src-sentinel-1',
              name: 'Escena Sentinel-2 Panguipulli',
              checksum: 'b'.repeat(64),
            },
          ],
        },
      },
    },
    ...overrides,
  };
}

describe('PilotReportPanel', () => {
  afterEach(() => {
    cleanup();
  });

  it('presenta el contenido científico, resultados, fuentes y procedencia completa del informe', () => {
    const report = buildSavedReport();
    render(
      <PilotReportPanel
        report={report}
        loading={false}
        error={null}
      />,
    );

    expect(
      screen.getByRole('heading', { name: 'Informe Piloto Lago Panguipulli' }),
    ).toBeInTheDocument();
    expect(
      screen.getByText('44444444-4444-4444-8444-444444444444'),
    ).toBeInTheDocument();
    expect(screen.getByText('baseline')).toBeInTheDocument();
    expect(screen.getByText('mean_clorofila_a')).toBeInTheDocument();
    expect(screen.getByText('14.2500 ug/L')).toBeInTheDocument();
    expect(screen.getByText('1.1250')).toBeInTheDocument();
    expect(screen.getByText('1.8750')).toBeInTheDocument();
    expect(
      screen.getByText('33333333-3333-4333-8333-333333333333'),
    ).toBeInTheDocument();
    expect(
      screen.getByText('55555555-5555-4555-8555-555555555555'),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Escena Sentinel-2 Panguipulli \(src-sentinel-1\)/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        'Resultado experimental preliminar; clorofila-a no confirma toxicidad.',
      ),
    ).toBeInTheDocument();
  });

  it('indica «No informado» cuando faltan scene_id, model_version_id y fuentes sin crear enlaces rotos', () => {
    const base = buildSavedReport({ model_version_id: null });
    const incompleteReport = buildSavedReport({
      model_version_id: null,
      report: {
        ...base.report,
        provenance: {
          ...base.report.provenance,
          scene_id: null,
          scene_identifier: 'No informado',
          model_version_id: null,
          manifest: {
            manifest_checksum: 'c'.repeat(64),
            storage_path: 'No informado',
            sources: 'No informado',
          },
        },
      },
    });

    const { container } = render(
      <PilotReportPanel
        report={incompleteReport}
        loading={false}
        error={null}
      />,
    );

    const sceneDetail = screen
      .getByText('Escena (scene_id)')
      .closest('.detail');
    expect(sceneDetail).toHaveTextContent('No informado');

    const modelDetail = screen
      .getByText('Versión del modelo (model_version_id)')
      .closest('.detail');
    expect(modelDetail).toHaveTextContent('No informado');

    const sourcesDetail = screen
      .getByText('Fuentes del manifiesto')
      .closest('.detail');
    expect(sourcesDetail).toHaveTextContent('No informado');

    expect(container.querySelectorAll('a')).toHaveLength(0);
  });

  it('muestra estados de carga, error con reintento y ausencia de datos', () => {
    const onRetry = vi.fn();
    const { rerender } = render(
      <PilotReportPanel
        report={null}
        loading={true}
        error={null}
      />,
    );
    expect(screen.getByRole('status')).toHaveTextContent(
      'Cargando informe piloto...',
    );

    rerender(
      <PilotReportPanel
        report={null}
        loading={false}
        error="No se pudo recuperar el informe piloto."
        onRetry={onRetry}
      />,
    );
    expect(screen.getByRole('alert')).toHaveTextContent(
      'No se pudo recuperar el informe piloto.',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Reintentar' }));
    expect(onRetry).toHaveBeenCalledTimes(1);

    rerender(
      <PilotReportPanel
        report={null}
        loading={false}
        error={null}
      />,
    );
    expect(screen.getByRole('status')).toHaveTextContent(
      'No se encontró un informe piloto guardado para este trabajo.',
    );
  });
});

describe('PilotReportPanel — descarga de índice de referencias (S3-84)', () => {
  const originalCreateObjectUrlDescriptor = Object.getOwnPropertyDescriptor(
    URL,
    'createObjectURL',
  );
  const originalRevokeObjectUrlDescriptor = Object.getOwnPropertyDescriptor(
    URL,
    'revokeObjectURL',
  );

  afterEach(() => {
    if (originalCreateObjectUrlDescriptor) {
      Object.defineProperty(
        URL,
        'createObjectURL',
        originalCreateObjectUrlDescriptor,
      );
    } else {
      Reflect.deleteProperty(URL, 'createObjectURL');
    }

    if (originalRevokeObjectUrlDescriptor) {
      Object.defineProperty(
        URL,
        'revokeObjectURL',
        originalRevokeObjectUrlDescriptor,
      );
    } else {
      Reflect.deleteProperty(URL, 'revokeObjectURL');
    }

    cleanup();
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('permite descargar el índice de referencias en JSON y Markdown desde el informe piloto', async () => {
    vi.useFakeTimers();

    const capturedBlobs: Blob[] = [];
    Object.defineProperty(URL, 'createObjectURL', {
      value: vi.fn((blob: Blob) => {
        capturedBlobs.push(blob);
        return `blob:http://localhost/panel-${capturedBlobs.length}`;
      }),
      configurable: true,
    });
    Object.defineProperty(URL, 'revokeObjectURL', {
      value: vi.fn(),
      configurable: true,
    });

    const originalCreateElement = document.createElement.bind(document);
    vi.spyOn(document, 'createElement').mockImplementation(((
      tagName: string,
    ) => {
      const element = originalCreateElement(tagName);
      if (tagName.toLowerCase() === 'a') {
        element.click = vi.fn();
      }
      return element;
    }) as typeof document.createElement);

    const report = buildSavedReport();
    render(
      <PilotReportPanel
        report={report}
        loading={false}
        error={null}
      />,
    );

    fireEvent.click(
      screen.getByRole('button', { name: 'Descargar índice (.json)' }),
    );
    fireEvent.click(
      screen.getByRole('button', { name: 'Descargar índice (.md)' }),
    );

    expect(capturedBlobs).toHaveLength(2);
    const jsonPayload = JSON.parse(await capturedBlobs[0].text());
    expect(jsonPayload.sections.report[0]).toMatchObject({
      id: '44444444-4444-4444-8444-444444444444',
      version: '0.3.0',
      link: '/scientific/jobs/11111111-1111-4111-8111-111111111111',
      status: 'present',
    });
    expect(jsonPayload.sections.dataset_manifest[0]).toMatchObject({
      id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
      status: 'missing',
      missingFields: ['link'],
    });

    const markdownPayload = await capturedBlobs[1].text();
    expect(markdownPayload).toContain('# Índice de Referencias — Piloto Lago Panguipulli');
    expect(markdownPayload).toContain('44444444-4444-4444-8444-444444444444');
    expect(markdownPayload).toContain('Sin enlace (referencia ausente)');

    vi.runAllTimers();
  });
});
