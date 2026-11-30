// @vitest-environment jsdom

import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  BLOB_REVOKE_DELAY_MS,
  buildPilotReferenceIndex,
  downloadPilotReferenceIndex,
  formatPilotReferenceIndexJson,
  formatPilotReferenceIndexMarkdown,
  normalizeReferenceLink,
  sanitizeMarkdownText,
} from './pilotReferenceIndex';

describe('pilotReferenceIndex (S3-84)', () => {
  const originalCreateObjectUrlDescriptor = Object.getOwnPropertyDescriptor(
    URL,
    'createObjectURL'
  );
  const originalRevokeObjectUrlDescriptor = Object.getOwnPropertyDescriptor(
    URL,
    'revokeObjectURL'
  );

  afterEach(() => {
    if (originalCreateObjectUrlDescriptor) {
      Object.defineProperty(
        URL,
        'createObjectURL',
        originalCreateObjectUrlDescriptor
      );
    } else {
      Object.defineProperty(URL, 'createObjectURL', {
      value: undefined,
      configurable: true,
    });
    }

    if (originalRevokeObjectUrlDescriptor) {
      Object.defineProperty(
        URL,
        'revokeObjectURL',
        originalRevokeObjectUrlDescriptor
      );
    } else {
      Reflect.deleteProperty(URL, 'revokeObjectURL');
    }

    document.body.innerHTML = '';
    vi.useRealTimers();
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
        link: 'https://api.aquabloom.cl/api/v1/datasets/versions/man-001/manifest',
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

    expect(index.summary).toEqual({
      total: 4,
      present: 4,
      missing: 0,
      emptySections: [],
    });
    expect(index.sections.report[0]).toMatchObject({
      id: 'rep-001',
      version: '1.0.0',
      link: '/scientific/jobs/job-001',
      status: 'present',
      missingFields: [],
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
    expect(markdown).toContain(
      '| Informe Piloto Clorofila-a | rep-001 | 1.0.0 | /scientific/jobs/job-001 | Presente |'
    );
  });

  it('distingue secciones vacías de referencias incompletas con campos faltantes explícitos', () => {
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

    expect(index.summary).toEqual({
      total: 3,
      present: 0,
      missing: 3,
      emptySections: ['library_resources'],
    });
    expect(index.sections.report[0]).toMatchObject({
      id: 'rep-002',
      version: '1.0.0',
      link: null,
      status: 'missing',
      missingFields: ['link'],
    });
    expect(index.sections.library_resources).toEqual([]);
    expect(index.sections.dataset_manifest[0]).toMatchObject({
      status: 'missing',
      missingFields: ['id', 'version', 'link'],
    });
    expect(index.sections.artifacts[0]).toMatchObject({
      status: 'missing',
      missingFields: ['version'],
    });

    const markdown = formatPilotReferenceIndexMarkdown(index);
    expect(markdown).toContain('_Sin elementos registrados en esta sección._');
    expect(markdown).toContain('Ausente (falta: link)');
    expect(markdown).toContain('Ausente (falta: id, version, link)');
    expect(markdown).toContain('Sin enlace (referencia ausente)');
    expect(markdown).toContain('No informada');
  });

  it('soporta múltiples elementos mezclando present y missing en una misma colección', () => {
    const index = buildPilotReferenceIndex({
      generatedAt: '2026-11-29T23:07:00Z',
      report: {
        id: 'rep-003',
        version: '1.0.0',
        link: '/scientific/jobs/job-003',
      },
      datasetManifest: {
        id: 'man-003',
        version: '1.0.0',
        link: '/datasets/versions/man-003',
      },
      libraryResources: [
        {
          id: 'lib-valid',
          version: '1.0.0',
          link: '/library/lib-valid',
          label: 'Protocolo válido',
        },
        {
          id: 'lib-incomplete',
          version: null,
          link: '/library/lib-incomplete',
          label: 'Nota sin versión',
        },
      ],
      artifacts: [
        {
          id: 'art-valid',
          version: '2.0.0',
          link: 'https://storage.aquabloom.cl/artifacts/model.bin',
          label: 'Modelo entrenado',
        },
        {
          id: 'art-missing-link',
          version: '2.0.0',
          link: null,
          label: 'Métricas sin enlace',
        },
      ],
    });

    expect(index.summary).toEqual({
      total: 6,
      present: 4,
      missing: 2,
      emptySections: [],
    });
    expect(index.sections.library_resources[0].status).toBe('present');
    expect(index.sections.library_resources[1]).toMatchObject({
      status: 'missing',
      missingFields: ['version'],
    });
    expect(index.sections.artifacts[0].status).toBe('present');
    expect(index.sections.artifacts[1]).toMatchObject({
      status: 'missing',
      missingFields: ['link'],
    });
  });

  it('rechaza enlaces malformados o inseguros y los clasifica como missing', () => {
    const invalidLinks = [
      'javascript:alert(1)',
      'data:text/html,<script>alert(1)</script>',
      '//evil.example.com/phish',
      '/\\evil.example.com/phish',
      'http://inseguro.example.com/recurso',
      'https://usuario:clave@example.com/recurso',
      'https://@example.com/recurso',
      '/ruta con espacios',
      'texto libre que no es enlace',
    ];

    for (const candidate of invalidLinks) {
      expect(normalizeReferenceLink(candidate)).toBeNull();
    }

    expect(normalizeReferenceLink('/library/res-123?v=1')).toBe(
      '/library/res-123?v=1'
    );
    expect(normalizeReferenceLink('https://aquabloom.cl/docs/piloto')).toBe(
      'https://aquabloom.cl/docs/piloto'
    );

    const index = buildPilotReferenceIndex({
      generatedAt: '2026-11-29T23:08:00Z',
      report: {
        id: 'rep-xss',
        version: '1.0.0',
        link: 'javascript:alert(1)',
      },
      datasetManifest: {
        id: 'man-proto',
        version: '1.0.0',
        link: '//attacker.example.org/manifest.json',
      },
      artifacts: [
        {
          id: 'art-cred',
          version: '1.0.0',
          link: 'https://admin:secret@example.com/artifact.bin',
        },
      ],
    });

    expect(index.summary.present).toBe(0);
    expect(index.summary.missing).toBe(3);
    expect(index.sections.report[0].link).toBeNull();
    expect(index.sections.dataset_manifest[0].link).toBeNull();
    expect(index.sections.artifacts[0].link).toBeNull();
  });

  it('sanitiza caracteres especiales (| y saltos de línea) en la exportación Markdown', () => {
    expect(sanitizeMarkdownText('A | B\nC\r\nD')).toBe('A \\| B C D');

    const index = buildPilotReferenceIndex({
      pilotName: 'Piloto | Lago\nPanguipulli',
      generatedAt: '2026-11-29T23:09:00Z',
      report: {
        id: 'rep|01\nA',
        version: '1.0|beta\r\n2',
        link: '/scientific/jobs/job-01',
        label: 'Informe | Principal\nLínea 2',
      },
      datasetManifest: {
        id: 'man-01',
        version: '1.0.0',
        link: '/datasets/man-01',
        label: 'Manifiesto | Oficial',
      },
    });

    const markdown = formatPilotReferenceIndexMarkdown(index);
    expect(markdown).toContain(
      '# Índice de Referencias — Piloto \\| Lago Panguipulli'
    );
    expect(markdown).toContain(
      '| Informe \\| Principal Línea 2 | rep\\|01 A | 1.0\\|beta 2 | /scientific/jobs/job-01 | Presente |'
    );
    expect(markdown).toContain(
      '| Manifiesto \\| Oficial | man-01 | 1.0.0 | /datasets/man-01 | Presente |'
    );
  });

  it('rechaza de forma controlada una fecha generatedAt que no sea ISO-8601 válida', () => {
    expect(() =>
      buildPilotReferenceIndex({
        generatedAt: 'no-es-una-fecha-iso',
      })
    ).toThrow(/ISO-8601/);

    expect(() =>
      buildPilotReferenceIndex({
        generatedAt: '2026-02-30T12:00:00Z',
      })
    ).toThrow(/ISO-8601/);
  });

  it('descarga Blob con MIME y contenido correctos, limpia el DOM y difiere revokeObjectURL', async () => {
    vi.useFakeTimers();

    const capturedBlobs: Blob[] = [];
    const createObjectUrlSpy = vi.fn((blob: Blob) => {
      capturedBlobs.push(blob);
      return `blob:http://localhost/index-${capturedBlobs.length}`;
    });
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
      pilotName: 'Piloto Lago Panguipulli',
      generatedAt: '2026-11-29T23:10:00Z',
      report: {
        id: 'rep-010',
        version: '1.0.0',
        link: '/scientific/jobs/job-010',
      },
    });

    const jsonFile = downloadPilotReferenceIndex(index, 'json');
    expect(jsonFile).toBe('indice-referencias-piloto.json');
    expect(createdAnchors[0]?.download).toBe('indice-referencias-piloto.json');
    expect(capturedBlobs[0]?.type).toBe('application/json;charset=utf-8');
    const jsonText = await capturedBlobs[0].text();
    expect(JSON.parse(jsonText).sections.report[0].id).toBe('rep-010');

    const mdFile = downloadPilotReferenceIndex(index, 'markdown');
    expect(mdFile).toBe('indice-referencias-piloto.md');
    expect(createdAnchors[1]?.download).toBe('indice-referencias-piloto.md');
    expect(capturedBlobs[1]?.type).toBe('text/markdown;charset=utf-8');
    const mdText = await capturedBlobs[1].text();
    expect(mdText).toContain('# Índice de Referencias — Piloto Lago Panguipulli');
    expect(mdText).toContain('rep-010');

    // Ningún nodo <a> debe quedar huérfano en document.body
    expect(document.body.querySelectorAll('a')).toHaveLength(0);

    // La revocación no se ejecuta síncronamente antes del temporizador diferido
    expect(revokeObjectUrlSpy).not.toHaveBeenCalled();
    vi.advanceTimersByTime(BLOB_REVOKE_DELAY_MS);
    expect(revokeObjectUrlSpy).toHaveBeenCalledTimes(2);
    expect(revokeObjectUrlSpy).toHaveBeenNthCalledWith(
      1,
      'blob:http://localhost/index-1'
    );
    expect(revokeObjectUrlSpy).toHaveBeenNthCalledWith(
      2,
      'blob:http://localhost/index-2'
    );
  });

  it('limpia el elemento <a> del DOM aunque anchor.click() lance un error y valida entorno DOM', () => {
    vi.useFakeTimers();

    const createObjectUrlSpy = vi.fn(() => 'blob:http://localhost/error-case');
    const revokeObjectUrlSpy = vi.fn();

    Object.defineProperty(URL, 'createObjectURL', {
      value: createObjectUrlSpy,
      configurable: true,
    });
    Object.defineProperty(URL, 'revokeObjectURL', {
      value: revokeObjectUrlSpy,
      configurable: true,
    });

    const originalCreateElement = document.createElement.bind(document);
    vi.spyOn(document, 'createElement').mockImplementation(((
      tagName: string
    ) => {
      const element = originalCreateElement(tagName);
      if (tagName.toLowerCase() === 'a') {
        element.click = () => {
          throw new Error('Fallo simulado al disparar descarga');
        };
      }
      return element;
    }) as typeof document.createElement);

    const index = buildPilotReferenceIndex({
      generatedAt: '2026-11-29T23:12:00Z',
    });

    expect(() => downloadPilotReferenceIndex(index, 'json')).toThrow(
      'Fallo simulado al disparar descarga'
    );
    expect(document.body.querySelectorAll('a')).toHaveLength(0);

    vi.advanceTimersByTime(BLOB_REVOKE_DELAY_MS);
    expect(revokeObjectUrlSpy).toHaveBeenCalledWith(
      'blob:http://localhost/error-case'
    );

    Object.defineProperty(URL, 'createObjectURL', {
      value: undefined,
      configurable: true,
    });
    expect(() => downloadPilotReferenceIndex(index, 'json')).toThrow(
      /entorno de navegador/i
    );
  });
});
