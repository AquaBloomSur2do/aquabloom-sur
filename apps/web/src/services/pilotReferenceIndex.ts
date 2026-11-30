export type ReferenceStatus = 'present' | 'missing';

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
  };
}

const SECTION_TITLES: Record<PilotReferenceCategory, string> = {
  report: 'Informe piloto',
  library_resources: 'Recursos de biblioteca',
  dataset_manifest: 'Manifiesto de dataset',
  artifacts: 'Artefactos',
};

function normalizeOptionalText(value?: string | null): string | null {
  if (typeof value !== 'string') {
    return null;
  }
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : null;
}

function normalizeReferenceItem(
  input: PilotReferenceInput | null | undefined,
  fallbackLabel: string
): PilotReferenceItem {
  const id = normalizeOptionalText(input?.id);
  const version = normalizeOptionalText(input?.version);
  const link = normalizeOptionalText(input?.link);
  const label = normalizeOptionalText(input?.label) ?? fallbackLabel;
  const status: ReferenceStatus =
    id !== null && version !== null && link !== null ? 'present' : 'missing';

  return {
    id,
    version,
    link,
    label,
    status,
  };
}

function normalizeCollection(
  items: PilotReferenceInput[] | undefined,
  emptyFallbackLabel: string
): PilotReferenceItem[] {
  if (!items || items.length === 0) {
    return [normalizeReferenceItem(null, emptyFallbackLabel)];
  }
  return items.map((item, idx) =>
    normalizeReferenceItem(item, `${emptyFallbackLabel} #${idx + 1}`)
  );
}

export function buildPilotReferenceIndex(
  input: PilotReferenceIndexInput
): PilotReferenceIndex {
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
    generatedAt:
      normalizeOptionalText(input.generatedAt) ?? new Date().toISOString(),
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
    },
  };
}

export function formatPilotReferenceIndexJson(
  index: PilotReferenceIndex
): string {
  return `${JSON.stringify(index, null, 2)}\n`;
}

export function formatPilotReferenceIndexMarkdown(
  index: PilotReferenceIndex
): string {
  const lines: string[] = [
    `# Índice de Referencias — ${index.pilotName}`,
    '',
    `- **Generado:** ${index.generatedAt}`,
    `- **Total de referencias:** ${index.summary.total} (${index.summary.present} presentes, ${index.summary.missing} ausentes)`,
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
    lines.push('| Referencia | ID | Versión | Enlace | Estado |');
    lines.push('| :--- | :--- | :--- | :--- | :--- |');

    for (const item of index.sections[category]) {
      const idText = item.id ?? 'No informado';
      const versionText = item.version ?? 'No informada';
      const linkText = item.link ?? 'Sin enlace (referencia ausente)';
      const statusText =
        item.status === 'present' ? 'Presente' : 'Ausente (missing)';
      lines.push(
        `| ${item.label} | ${idText} | ${versionText} | ${linkText} | ${statusText} |`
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
  document.body.appendChild(anchor);
  anchor.click();
  document.body.removeChild(anchor);
  URL.revokeObjectURL(url);

  return filename;
}
