import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ScientificJobDetail } from './ScientificJobDetail';
import { executionsService, type JobStatusResponse } from '../services/executions';
import fixtureJson from '../test/fixtures/scientificEstimationResult.json';
import { interpretAsMobile, type MobileEstimationView } from '../test/mobileReferenceAdapter';

// S3-62 / AQU-400: el lado web es la vista productiva ScientificJobDetail
// (resolución + renderizado reales); el lado móvil es el adaptador de referencia
// derivado del contrato documentado. Ninguno reimplementa al otro.

const { mockGetJobStatus } = vi.hoisted(() => ({ mockGetJobStatus: vi.fn() }));

// Mocks de red/sesión: la prueba no depende de `.env`, Supabase ni del Gateway.
vi.mock('../lib/supabase', () => ({
  supabase: { auth: { getSession: vi.fn(), signOut: vi.fn() } },
}));

vi.mock('../services/executions', () => ({
  executionsService: { getJobStatus: mockGetJobStatus },
}));

vi.mock('../components/Map/BaseMap', () => ({
  default: () => <div data-testid="base-map" />,
}));

const BASE_FIXTURE = fixtureJson as unknown as JobStatusResponse;
const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
// Texto que la vista web muestra cuando no hay unidad ("Sin unidad"; S3-39 lo
// cambia a "No informada por la API"). Ambos indican ausencia, no una unidad.
const MISSING_UNIT_TEXT = /^(Sin unidad|No informada por la API|Unidad no informada por la API)$/;
// Vocabulario visible del badge de estado, solo para localizarlo en el DOM.
const STATUS_BADGE_LABELS: Record<JobStatusResponse['status'], string> = {
  completed: 'Completado',
  failed: 'Fallido',
  running: 'En ejecución',
  queued: 'En cola',
};

function variant(mutate: (job: JobStatusResponse) => void): JobStatusResponse {
  const job = structuredClone(BASE_FIXTURE);
  mutate(job);
  return job;
}

async function renderWeb(job: JobStatusResponse) {
  mockGetJobStatus.mockResolvedValue(job);
  render(
    <MemoryRouter initialEntries={[`/scientific/jobs/${job.job_id}`]}>
      <Routes>
        <Route path="/scientific/jobs/:jobId" element={<ScientificJobDetail />} />
      </Routes>
    </MemoryRouter>
  );
  await screen.findByRole('heading', { level: 2, name: 'Resultado' });
}

function sectionByHeading(name: string | RegExp): HTMLElement {
  const section = screen.getByRole('heading', { level: 2, name }).closest('section');
  expect(section).not.toBeNull();
  return section as HTMLElement;
}

const statusSection = () => sectionByHeading(/^Estado de(l experimento| la estimación)$/);
const resultSection = () => sectionByHeading('Resultado');

/** Valor de un bloque `.detail` identificado por su etiqueta, dentro de una sección. */
function detailText(container: HTMLElement, label: string): string {
  const labelElement = within(container).getByText(label, { selector: '.detail > span' });
  const detail = labelElement.closest('.detail') as HTMLElement;
  return (detail.textContent ?? '').slice((labelElement.textContent ?? '').length).trim();
}

function configValue(key: string): string | null {
  const term = within(sectionByHeading('Trazabilidad')).queryByText(key, { selector: 'dt' });
  return term?.nextElementSibling?.textContent ?? null;
}

function readWebPoints() {
  const table = screen.getByRole('table', { name: 'Estimaciones puntuales de la escena' });
  return within(table)
    .getAllByRole('row')
    .slice(1)
    .map((row) => {
      const cells = within(row).getAllByRole('cell');
      return {
        label: cells[0].firstElementChild?.textContent ?? null,
        value: Number(cells[1].textContent),
        unit: cells[2].textContent ?? '',
        warning: cells[3].textContent ?? '',
      };
    });
}

function expectSameIdentifierAndStatus(mobile: MobileEstimationView) {
  const section = statusSection();
  expect(detailText(section, 'ID del trabajo')).toBe(mobile.identifier);
  expect(within(section).getByText(STATUS_BADGE_LABELS[mobile.status])).toBeInTheDocument();
  for (const [status, label] of Object.entries(STATUS_BADGE_LABELS)) {
    if (status !== mobile.status) {
      expect(within(section).queryByText(label)).not.toBeInTheDocument();
    }
  }
}

function expectSameProvenance(mobile: MobileEstimationView) {
  const result = resultSection();
  const { provenance } = mobile;
  expect(within(result).getByRole('heading', { level: 3, name: 'Evidencia de origen' })).toBeInTheDocument();
  expect(detailText(result, 'Modelo utilizado')).toBe(
    `${provenance.modelName} (${provenance.modelVersionId})`
  );
  expect(
    within(result).getByRole('link', { name: `Ver entrenamiento ${provenance.trainingJobId}` })
  ).toHaveAttribute('href', `/scientific/jobs/${provenance.trainingJobId}`);
  expect(detailText(result, 'Dataset de origen')).toBe(provenance.datasetId);
  expect(detailText(result, 'Versión del dataset de origen')).toBe(provenance.datasetVersionId);
  expect(configValue('scene_id')).toBe(provenance.sceneId);
}

function expectSamePoints(mobile: MobileEstimationView) {
  const webPoints = readWebPoints();
  expect(webPoints.map(({ label, value, unit }) => ({ label, value, unit }))).toEqual(
    mobile.points.map((point) => ({
      label: point.label,
      value: point.value,
      unit: point.unit ?? expect.stringMatching(MISSING_UNIT_TEXT),
    }))
  );
}

describe('Compatibilidad web y móvil del resultado científico (S3-62 / AQU-400)', () => {
  beforeEach(() => {
    mockGetJobStatus.mockReset();
  });

  afterEach(() => {
    cleanup();
  });

  it('el fixture compartido usa UUID canónicos en identificadores y procedencia', () => {
    const mobile = interpretAsMobile(BASE_FIXTURE);
    const ids = [
      mobile.identifier,
      mobile.provenance.modelVersionId,
      mobile.provenance.trainingJobId,
      mobile.provenance.datasetId,
      mobile.provenance.datasetVersionId,
      mobile.provenance.sceneId,
      BASE_FIXTURE.requested_by,
    ];
    for (const id of ids) {
      expect(id).toMatch(UUID_PATTERN);
    }
  });

  it('interpreta el mismo resultado con la misma unidad, identificador y procedencia en web y móvil', async () => {
    const mobile = interpretAsMobile(BASE_FIXTURE);
    expect(mobile.provenance).toEqual({
      modelName: 'random_forest',
      modelVersionId: '55555555-5555-4555-8555-555555555555',
      trainingJobId: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
      datasetId: '77777777-7777-4777-8777-777777777777',
      datasetVersionId: '88888888-8888-4888-8888-888888888888',
      sceneId: '66666666-6666-4666-8666-666666666666',
    });
    expect(mobile.points).toEqual([
      { label: 'Estación Centro', value: 14.8, unit: 'ug/L' },
      { label: 'Estación Norte', value: 18.2, unit: 'ug/L' },
    ]);

    await renderWeb(BASE_FIXTURE);

    expectSameIdentifierAndStatus(mobile);
    expectSameProvenance(mobile);
    expectSamePoints(mobile);
    expect(executionsService.getJobStatus).toHaveBeenCalledWith(
      mobile.identifier,
      expect.any(AbortSignal)
    );

    // RN-09: las advertencias del contrato llegan a cada fila de la tabla web.
    for (const point of readWebPoints()) {
      for (const warning of mobile.warnings) {
        expect(point.warning).toContain(warning);
      }
    }
  });

  it('muestra las banderas de origen tal como llegan, incluida scene_is_synthetic, sin clasificarlas como "Mixto"', async () => {
    const mobile = interpretAsMobile(BASE_FIXTURE);
    expect(mobile.originFlags).toEqual({
      is_synthetic: false,
      dataset_is_synthetic: true,
      scene_is_synthetic: false,
    });

    await renderWeb(BASE_FIXTURE);

    const result = resultSection();
    for (const [key, value] of Object.entries(mobile.originFlags)) {
      expect(detailText(result, key)).toBe(String(value));
    }
    expect(screen.queryByText(/mixto/i)).not.toBeInTheDocument();
  });

  it.each([
    [
      'unidad solo en la raíz del resultado',
      (job: JobStatusResponse) => {
        for (const point of job.result?.predictions ?? []) {
          if (typeof point === 'object') delete point.unit;
        }
      },
      ['ug/L', 'ug/L'],
    ],
    [
      'unidad por punto prevalece y la raíz completa el punto sin unidad',
      (job: JobStatusResponse) => {
        const [first, second] = job.result?.predictions ?? [];
        if (typeof first === 'object') first.unit = 'mg/m3';
        if (typeof second === 'object') delete second.unit;
      },
      ['mg/m3', 'ug/L'],
    ],
    [
      'sin unidad en la raíz ni en los puntos',
      (job: JobStatusResponse) => {
        if (job.result) delete job.result.unit;
        for (const point of job.result?.predictions ?? []) {
          if (typeof point === 'object') delete point.unit;
        }
      },
      [null, null],
    ],
  ])('aplica la misma precedencia de unidad: %s', async (_case, mutate, expectedUnits) => {
    const job = variant(mutate);
    const mobile = interpretAsMobile(job);
    expect(mobile.points.map((point) => point.unit)).toEqual(expectedUnits);

    await renderWeb(job);

    expectSamePoints(mobile);
    if (expectedUnits.every((unit) => unit === null)) {
      for (const point of readWebPoints()) {
        expect(point.unit).not.toContain('ug/L');
      }
    }
  });

  it('usa job.status como fuente de verdad aunque result.status quede desactualizado', async () => {
    const job = variant((draft) => {
      if (draft.result) draft.result.status = 'running';
    });
    const mobile = interpretAsMobile(job);
    expect(mobile.status).toBe('completed');

    await renderWeb(job);

    expectSameIdentifierAndStatus(mobile);
  });

  it('deriva la misma procedencia desde config cuando el resultado no la informa', async () => {
    const job = variant((draft) => {
      if (draft.result) {
        delete draft.result.model_name;
        delete draft.result.training_job_id;
        delete draft.result.dataset_id;
        delete draft.result.dataset_version_id;
      }
      draft.dataset_version_id = null;
      draft.scene_id = null;
      draft.config = {
        ...draft.config,
        model_name: 'random_forest',
        training_job_id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
        dataset_id: '77777777-7777-4777-8777-777777777777',
        dataset_version_id: '88888888-8888-4888-8888-888888888888',
      };
    });
    const mobile = interpretAsMobile(job);
    expect(mobile.provenance).toEqual(interpretAsMobile(BASE_FIXTURE).provenance);

    await renderWeb(job);

    expectSameProvenance(mobile);
  });

  it('deriva el entrenamiento de origen desde model_artifact.job_id', async () => {
    const job = variant((draft) => {
      if (draft.result) {
        delete draft.result.training_job_id;
        draft.result.model_artifact = {
          job_id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
          checksum: null,
          storage_path: null,
        };
      }
    });
    const mobile = interpretAsMobile(job);
    expect(mobile.provenance.trainingJobId).toBe('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa');

    await renderWeb(job);

    expectSameProvenance(mobile);
  });
});
