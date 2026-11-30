// @vitest-environment jsdom

import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  buildPilotReferenceIndex,
  downloadPilotReferenceIndex,
  formatPilotReferenceIndexJson,
  formatPilotReferenceIndexMarkdown,
} from './pilotReferenceIndex';

describe('pilotReferenceIndex (S3-84)', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('enumera informe, recursos, manifiesto y artefactos completos como present', () => {
    const index = buildPilotReferenceIndex({
      pilotName: 'Piloto Lago Panguipulli',
      generatedAt: '2026-11-29T23:00:00Z',
      report: {
        id: 'rep-001',
        version: '1.0.0',
        link: '/scientific/jobs/job-001',
        label: 'Informe Piloto Clorofila-a',
      },
      libraryResources: [
        {
          id: 'lib-001',
          version: '1.2.0',
          link: '/library/lib-001',
          label: 'Guía de muestreo limnológico',
        },
      ],
      datasetManifest: {
        id: 'man-001',
        version: '2026.11',
        link: '/api/v1/datasets/versions/man-001/manifest',
        label: 'Manifiesto Sentinel-2 Panguipulli',
      },
      artifacts: [
        {
          id: 'art-001',
          version: '0.3.0',
          link: '/api/v1/executions/job-001/artifact',
          label: 'Modelo baseline serializado',
        },
      ],
    });

    expect(index.summary).toEqual({ total: 4, present: 4, missing: 0 });
    expect(index.sections.report[0]).toMatchObject({
      id: 'rep-001',
      version: '1.0.0',
      link: '/scientific/jobs/job-001',
      status: 'present',
    });
    expect(index.sections.library_resources[0].status).toBe('present');
    expect(index.sections.dataset_manifest[0].status).toBe('present');
    expect(index.sections.artifacts[0].status).toBe('present');

    const parsedJson = JSON.parse(formatPilotReferenceIndexJson(index));
    expect(parsedJson.sections.report[0].status).toBe('present');

    const markdown = formatPilotReferenceIndexMarkdown(index);
    expect(markdown).toContain('## Informe piloto');
    expect(markdown).toContain('## Recursos de biblioteca');
    expect(markdown).toContain('## Manifiesto de dataset');
    expect(markdown).toContain('## Artefactos');
    expect(markdown).toContain('| Informe Piloto Clorofila-a | rep-001 | 1.0.0 | /scientific/jobs/job-001 | Presente |');
  });

  it('identifica referencias ausentes sin inventar identificadores, versiones ni enlaces', () => {
    const index = buildPilotReferenceIndex({
      generatedAt: '2026-11-29T23:05:00Z',
      report: {
        id: 'rep-002',
        version: '1.0.0',
        link: null,
      },
      libraryResources: [],
      datasetManifest: null,
      artifacts: [
        {
          id: 'art-002',
          version: '   ',
          link: '/artifacts/art-002',
        },
      ],
    });

    expect(index.summary).toEqual({ total: 4, present: 0, missing: 4 });
    expect(index.sections.report[0]).toMatchObject({
      id: 'rep-002',
      version: '1.0.0',
      link: null,
      status: 'missing',
    });
    expect(index.sections.library_resources[0].status).toBe('missing');
    expect(index.sections.dataset_manifest[0].status).toBe('missing');
    expect(index.sections.artifacts[0].status).toBe('missing');

    const markdown = formatPilotReferenceIndexMarkdown(index);
    expect(markdown).toContain('Ausente (missing)');
    expect(markdown).toContain('Sin enlace (referencia ausente)');
    expect(markdown).toContain('No informada');
  });

  it('descarga el archivo JSON o Markdown con el nombre esperado', () => {
    const createObjectUrlSpy = vi.fn(() => 'blob:http://localhost/index');
    const revokeObjectUrlSpy = vi.fn();
    const clickSpy = vi.fn();

    Object.defineProperty(URL, 'createObjectURL', {
      value: createObjectUrlSpy,
      configurable: true,
    });
    Object.defineProperty(URL, 'revokeObjectURL', {
      value: revokeObjectUrlSpy,
      configurable: true,
    });

    const originalCreateElement = document.createElement.bind(document);
    const createdAnchors: HTMLAnchorElement[] = [];
    vi.spyOn(document, 'createElement').mockImplementation(((
      tagName: string
    ) => {
      const element = originalCreateElement(tagName);
      if (tagName.toLowerCase() === 'a') {
        createdAnchors.push(element as HTMLAnchorElement);
        element.click = clickSpy;
      }
      return element;
    }) as typeof document.createElement);

    const index = buildPilotReferenceIndex({
      generatedAt: '2026-11-29T23:10:00Z',
    });

    const jsonFile = downloadPilotReferenceIndex(index, 'json');
    expect(jsonFile).toBe('indice-referencias-piloto.json');
    expect(createdAnchors[0]?.download).toBe('indice-referencias-piloto.json');

    const mdFile = downloadPilotReferenceIndex(index, 'markdown');
    expect(mdFile).toBe('indice-referencias-piloto.md');
    expect(createdAnchors[1]?.download).toBe('indice-referencias-piloto.md');

    expect(createObjectUrlSpy).toHaveBeenCalledTimes(2);
    expect(clickSpy).toHaveBeenCalledTimes(2);
    expect(revokeObjectUrlSpy).toHaveBeenCalledTimes(2);
  });
});
