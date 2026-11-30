import { afterEach, describe, expect, it, vi } from 'vitest';
import { apiClient } from './apiClient';
import { resolveOrganizationId } from './executions';
import { pilotReportsService } from './pilotReports';

vi.mock('./apiClient', () => ({
  apiClient: {
    get: vi.fn(),
  },
}));

vi.mock('./executions', () => ({
  resolveOrganizationId: vi.fn(),
}));

describe('pilotReportsService', () => {
  afterEach(() => {
    vi.clearAllMocks();
  });

  it('recupera por ID y normaliza el id de la fila a report_id', async () => {
    const reportId = '77777777-7777-4777-8777-777777777777';
    const signal = new AbortController().signal;
    vi.mocked(resolveOrganizationId).mockResolvedValue(
      'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
    );
    vi.mocked(apiClient.get).mockResolvedValue({
      id: reportId,
    });

    const report = await pilotReportsService.getPilotReportById(
      reportId,
      signal,
    );

    expect(apiClient.get).toHaveBeenCalledWith(`pilot-reports/${reportId}`, {
      signal,
      headers: {
        'X-Organization-ID': 'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
      },
    });
    expect(report.report_id).toBe(reportId);
  });

  it('rechaza una respuesta que no corresponde al ID solicitado', async () => {
    const reportId = '77777777-7777-4777-8777-777777777777';
    vi.mocked(resolveOrganizationId).mockResolvedValue(null);
    vi.mocked(apiClient.get).mockResolvedValue({
      id: '88888888-8888-4888-8888-888888888888',
    });

    await expect(
      pilotReportsService.getPilotReportById(reportId),
    ).rejects.toThrow('La API devolvió un informe piloto distinto al solicitado.');
  });
});
