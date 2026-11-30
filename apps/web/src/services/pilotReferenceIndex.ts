import type { SavedPilotReport } from './pilotReports';
import type { JobStatusResponse } from './executions';

export type ReferenceStatus = 'present' | 'missing';

export type ReferenceFieldKey = 'id' | 'version' | 'link';

export type PilotReferenceCategory =
  | 'report'
  | 'library_resources'
  | 'dataset_manifest'
  | 'artifacts';

export interface PilotReferenceInput {
  id?: string | null;
  version?: string | null;
  link?: string | null;
  label?: string | null;
}

export interface PilotReferenceItem {
  id: string | null;
  version: string | null;
  link: string | null;
  label: string;
  status: ReferenceStatus;
  missingFields: ReferenceFieldKey[];
}

export interface PilotReferenceIndexInput {
  pilotName?: string;
  generatedAt?: string;
  report?: PilotReferenceInput | null;
  libraryResources?: PilotReferenceInput[];
  datasetManifest?: PilotReferenceInput | null;
  artifacts?: PilotReferenceInput[];
}

export interface PilotReferenceIndex {
  pilotName: string;
  generatedAt: string;
  sections: {
    report: PilotReferenceItem[];
    library_resources: PilotReferenceItem[];
    dataset_manifest: PilotReferenceItem[];
    artifacts: PilotReferenceItem[];
  };
  summary: {
    total: number;
    present: number;
    missing: number;
    emptySections: PilotReferenceCategory[];
  };
}

export const BLOB_REVOKE_DELAY_MS = 1000;

const SECTION_TITLES: Record<PilotReferenceCategory, string> = {
  report: 'Informe piloto',
  library_resources: 'Recursos de biblioteca',
  dataset_manifest: 'Manifiesto de dataset',
  artifacts: 'Artefactos',
};

const ISO_8601_TIMESTAMP_REGEX =
  /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})$/;

function normalizeOptionalText(value?: string | null): string | null {
  if (typeof value !== 'string') {
    return null;
  }
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : null;
}

export function isValidIsoTimestamp(value: string): boolean {
  const match = ISO_8601_TIMESTAMP_REGEX.exec(value);
  if (!match) {
    return false;
  }

  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const hour = Number(match[4]);
  const minute = Number(match[5]);
  const second = Number(match[6]);

  if (
    month < 1 ||
    month > 12 ||
    day < 1 ||
    day > 31 ||
    hour > 23 ||
    minute > 59 ||
    second > 59
  ) {
    return false;
  }

  const calendarCheck = new Date(Date.UTC(year, month - 1, day));
  if (
    calendarCheck.getUTCFullYear() !== year ||
    calendarCheck.getUTCMonth() !== month - 1 ||
    calendarCheck.getUTCDate() !== day
  ) {
    return false;
  }

  return Number.isFinite(Date.parse(value));
}

function resolveGeneratedAt(generatedAt?: string): string {
  if (generatedAt === undefined) {
    return new Date().toISOString();
  }
  const trimmed = generatedAt.trim();
  if (!isValidIsoTimestamp(trimmed)) {
    throw new Error(
      'La fecha generatedAt debe tener un formato ISO-8601 válido.'
    );
  }
  return trimmed;
}

export function normalizeReferenceLink(value?: string | null): string | null {
  const trimmed = normalizeOptionalText(value);
  if (!trimmed) {
    return null;
  }

  // Rechaza espacios, barras invertidas o caracteres de control en cualquier enlace
  if (/[\s\\]/.test(trimmed)) {
    return null;
  }
  for (let i = 0; i < trimmed.length; i += 1) {
    const code = trimmed.charCodeAt(i);
    if (code <= 31 || code === 127) {
      return null;
    }
  }

  // Rutas internas válidas de la aplicación: inician con '/' pero nunca '//'
  if (trimmed.startsWith('/')) {
    if (trimmed.startsWith('//')) {
      return null;
    }
    try {
      const parsedInternal = new URL(trimmed, 'https://app.aquabloom.local');
      if (parsedInternal.origin !== 'https://app.aquabloom.local') {
        return null;
      }
      return trimmed;
    } catch {
      return null;
    }
  }

  // URLs externas permitidas únicamente por HTTPS sin credenciales embebidas
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== 'https:') {
      return null;
    }
    if (
      parsed.username !== '' ||
      parsed.password !== '' ||
      /^https:\/\/[^/]*@/i.test(trimmed)
    ) {
      return null;
    }
    if (!parsed.hostname) {
      return null;
    }
    return trimmed;
  } catch {
    return null;
  }
}

export function sanitizeMarkdownText(value: string): string {
  return value
    .replace(/\r\n|\r|\n/g, ' ')
    .replace(/\\/g, '\\\\')
    .replace(/\|/g, '\\|');
}

function normalizeReferenceItem(
  input: PilotReferenceInput | null | undefined,
  fallbackLabel: string
): PilotReferenceItem {
  const id = normalizeOptionalText(input?.id);
  const version = normalizeOptionalText(input?.version);
  const link = normalizeReferenceLink(input?.link);
  const label = normalizeOptionalText(input?.label) ?? fallbackLabel;

  const missingFields: ReferenceFieldKey[] = [];
  if (id === null) {
    missingFields.push('id');
  }
  if (version === null) {
    missingFields.push('version');
  }
  if (link === null) {
    missingFields.push('link');
  }

  const status: ReferenceStatus =
    missingFields.length === 0 ? 'present' : 'missing';

  return {
    id,
    version,
    link,
    label,
    status,
    missingFields,
  };
}

function normalizeCollection(
  items: PilotReferenceInput[] | undefined,
  itemPrefixLabel: string
): PilotReferenceItem[] {
  if (!items || items.length === 0) {
    return [];
  }
  return items.map((item, idx) =>
    normalizeReferenceItem(item, `${itemPrefixLabel} #${idx + 1}`)
  );
}

export function buildPilotReferenceIndex(
  input: PilotReferenceIndexInput
): PilotReferenceIndex {
  const generatedAt = resolveGeneratedAt(input.generatedAt);
  const report = [
    normalizeReferenceItem(input.report, 'Informe piloto principal'),
  ];
  const libraryResources = normalizeCollection(
    input.libraryResources,
    'Recurso de biblioteca'
  );
  const datasetManifest = [
    normalizeReferenceItem(
      input.datasetManifest,
      'Manifiesto oficial de dataset'
    ),
  ];
  const artifacts = normalizeCollection(
    input.artifacts,
    'Artefacto del piloto'
  );

  const emptySections: PilotReferenceCategory[] = [];
  if (libraryResources.length === 0) {
    emptySections.push('library_resources');
  }
  if (artifacts.length === 0) {
    emptySections.push('artifacts');
  }

  const allItems = [
    ...report,
    ...libraryResources,
    ...datasetManifest,
    ...artifacts,
  ];
  const present = allItems.filter((item) => item.status === 'present').length;
  const missing = allItems.length - present;

  return {
    pilotName:
      normalizeOptionalText(input.pilotName) ?? 'Piloto Lago Panguipulli',
    generatedAt,
    sections: {
      report,
      library_resources: libraryResources,
      dataset_manifest: datasetManifest,
      artifacts,
    },
    summary: {
      total: allItems.length,
      present,
      missing,
      emptySections,
    },
  };
}

export function buildPilotReferenceIndexFromSavedReport(
  savedReport: SavedPilotReport,
  pilotName = 'Piloto Lago Panguipulli'
): PilotReferenceIndex {
  const jobId = normalizeOptionalText(savedReport.job_id);
  const datasetVersionId =
    normalizeOptionalText(savedReport.report.provenance.dataset_version_id) ??
    normalizeOptionalText(savedReport.dataset_version_id);
  const modelVersionId =
    normalizeOptionalText(savedReport.report.provenance.model_version_id) ??
    normalizeOptionalText(savedReport.model_version_id);
  const rawGeneratedAt = normalizeOptionalText(savedReport.report.generated_at);

  const artifacts: PilotReferenceInput[] = modelVersionId
    ? [
        {
          id: modelVersionId,
          version: savedReport.report.method.code_version,
          link: null,
          label: 'Artefacto de modelo asociado',
        },
      ]
    : [];

  return buildPilotReferenceIndex({
    pilotName,
    generatedAt:
      rawGeneratedAt && isValidIsoTimestamp(rawGeneratedAt)
        ? rawGeneratedAt
        : undefined,
    report: {
      id: savedReport.report_id,
      version: savedReport.report.method.code_version,
      link: jobId ? `/scientific/jobs/${encodeURIComponent(jobId)}` : null,
      label: savedReport.title ?? 'Informe piloto',
    },
    libraryResources: [],
    datasetManifest: {
      id: datasetVersionId,
      version: datasetVersionId,
      link: null,
      label: 'Manifiesto de dataset',
    },
    artifacts,
  });
}

export function buildPilotReferenceIndexFromJob(
  job: JobStatusResponse,
  savedReport?: SavedPilotReport | null,
  pilotName = 'Piloto Lago Panguipulli'
): PilotReferenceIndex {
  if (savedReport) {
    return buildPilotReferenceIndexFromSavedReport(savedReport, pilotName);
  }

  const jobId = normalizeOptionalText(job.job_id ?? job.id);
  const reportId =
    normalizeOptionalText(job.pilot_report_id) ??
    normalizeOptionalText(job.report_id) ??
    normalizeOptionalText(job.result?.pilot_report_id) ??
    normalizeOptionalText(job.result?.report_id);
  const datasetVersionId =
    normalizeOptionalText(job.result?.dataset_version_id) ??
    normalizeOptionalText(job.dataset_version_id) ??
    normalizeOptionalText(
      typeof job.config?.dataset_version_id === 'string'
        ? job.config.dataset_version_id
        : null
    );
  const modelVersionId =
    normalizeOptionalText(job.result?.model_version_id) ??
    normalizeOptionalText(job.model_version_id);
  const processingVersion =
    normalizeOptionalText(job.result?.version) ??
    normalizeOptionalText(job.result?.reproducibility?.processing_revision);

  const artifacts: PilotReferenceInput[] = modelVersionId
    ? [
        {
          id: modelVersionId,
          version: processingVersion,
          link: null,
          label: 'Artefacto de modelo asociado',
        },
      ]
    : [];

  return buildPilotReferenceIndex({
    pilotName,
    report: {
      id: reportId,
      version: processingVersion,
      link:
        reportId && jobId
          ? `/scientific/jobs/${encodeURIComponent(jobId)}`
          : null,
      label: 'Informe piloto',
    },
    libraryResources: [],
    datasetManifest: {
      id: datasetVersionId,
      version: datasetVersionId,
      link: null,
      label: 'Manifiesto de dataset',
    },
    artifacts,
  });
}

export function formatPilotReferenceIndexJson(
  index: PilotReferenceIndex
): string {
  return `${JSON.stringify(index, null, 2)}\n`;
}

export function formatPilotReferenceIndexMarkdown(
  index: PilotReferenceIndex
): string {
  const safePilotName = sanitizeMarkdownText(index.pilotName);
  const safeGeneratedAt = sanitizeMarkdownText(index.generatedAt);
  const emptySectionsText =
    index.summary.emptySections.length > 0
      ? index.summary.emptySections
          .map((category) => SECTION_TITLES[category])
          .join(', ')
      : 'Ninguna';

  const lines: string[] = [
    `# Índice de Referencias — ${safePilotName}`,
    '',
    `- **Generado:** ${safeGeneratedAt}`,
    `- **Total de referencias evaluadas:** ${index.summary.total} (${index.summary.present} presentes, ${index.summary.missing} ausentes/incompletas)`,
    `- **Secciones sin elementos:** ${sanitizeMarkdownText(emptySectionsText)}`,
    '',
  ];

  const categories: PilotReferenceCategory[] = [
    'report',
    'library_resources',
    'dataset_manifest',
    'artifacts',
  ];

  for (const category of categories) {
    lines.push(`## ${SECTION_TITLES[category]}`);
    lines.push('');

    const sectionItems = index.sections[category];
    if (sectionItems.length === 0) {
      lines.push('_Sin elementos registrados en esta sección._');
      lines.push('');
      continue;
    }

    lines.push('| Referencia | ID | Versión | Enlace | Estado |');
    lines.push('| :--- | :--- | :--- | :--- | :--- |');

    for (const item of sectionItems) {
      const labelText = sanitizeMarkdownText(item.label);
      const idText = sanitizeMarkdownText(item.id ?? 'No informado');
      const versionText = sanitizeMarkdownText(item.version ?? 'No informada');
      const linkText = sanitizeMarkdownText(
        item.link ?? 'Sin enlace (referencia ausente)'
      );
      const statusText =
        item.status === 'present'
          ? 'Presente'
          : `Ausente (falta: ${item.missingFields.join(', ')})`;

      lines.push(
        `| ${labelText} | ${idText} | ${versionText} | ${linkText} | ${sanitizeMarkdownText(statusText)} |`
      );
    }
    lines.push('');
  }

  return `${lines.join('\n').trimEnd()}\n`;
}

export function downloadPilotReferenceIndex(
  index: PilotReferenceIndex,
  format: 'json' | 'markdown' = 'json'
): string {
  if (
    typeof document === 'undefined' ||
    typeof document.createElement !== 'function' ||
    !document.body ||
    typeof URL === 'undefined' ||
    typeof URL.createObjectURL !== 'function'
  ) {
    throw new Error(
      'La descarga del índice de referencias requiere un entorno de navegador con soporte DOM y URL.createObjectURL.'
    );
  }

  const isJson = format === 'json';
  const content = isJson
    ? formatPilotReferenceIndexJson(index)
    : formatPilotReferenceIndexMarkdown(index);
  const filename = isJson
    ? 'indice-referencias-piloto.json'
    : 'indice-referencias-piloto.md';
  const mimeType = isJson
    ? 'application/json;charset=utf-8'
    : 'text/markdown;charset=utf-8';

  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;

  try {
    document.body.appendChild(anchor);
    anchor.click();
  } finally {
    if (anchor.parentNode) {
      anchor.parentNode.removeChild(anchor);
    }
    const schedule =
      typeof window !== 'undefined' && typeof window.setTimeout === 'function'
        ? window.setTimeout.bind(window)
        : setTimeout;
    schedule(() => {
      if (typeof URL.revokeObjectURL === 'function') {
        URL.revokeObjectURL(url);
      }
    }, BLOB_REVOKE_DELAY_MS);
  }

  return filename;
}
