import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from './apiClient';

const { mockGet, mockPost, fetchWithSession } = vi.hoisted(() => ({
  mockGet: vi.fn(),
  mockPost: vi.fn(),
  fetchWithSession: vi.fn(),
}));

vi.mock('./apiClient', async (importOriginal) => {
  const original = await importOriginal<typeof import('./apiClient')>();
  return { ...original, apiClient: { get: mockGet, post: mockPost } };
});

vi.mock('./sessionFetch', () => ({
  API_V1_BASE_URL: 'https://api.example/api/v1',
  fetchWithSession,
}));

const { copernicusApi, describeJobError, fetchPreviewImage } =
  await import('./copernicus');

describe('servicio de Copernicus', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('pide la imagen con la sesión y devuelve un blob URL', async () => {
    fetchWithSession.mockResolvedValue(
      new Response(new Blob(['png']), { status: 200 })
    );
    const createObjectURL = vi.fn(() => 'blob:imagen');
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL }));

    const url = await fetchPreviewImage('lake-1', 'S2B_MSIL2A_X', 'ndci');

    expect(url).toBe('blob:imagen');
    expect(fetchWithSession).toHaveBeenCalledWith(
      'https://api.example/api/v1/lakes/lake-1/satellite-preview/image?scene_id=S2B_MSIL2A_X&kind=ndci'
    );
  });

  it('convierte la respuesta de error en ApiError con el mensaje de la API', async () => {
    fetchWithSession.mockResolvedValue(
      new Response(
        JSON.stringify({
          error: 'ServiceUnavailable',
          message: 'No habilitada.',
        }),
        {
          status: 503,
          headers: { 'content-type': 'application/json' },
        }
      )
    );

    const failure = fetchPreviewImage('lake-1', 'S2B_MSIL2A_X', 'true_color');
    await expect(failure).rejects.toBeInstanceOf(ApiError);
    await expect(failure).rejects.toMatchObject({
      status: 503,
      message: 'No habilitada.',
    });
  });

  it('envía la clave de idempotencia y filtra solo estimaciones satelitales', async () => {
    mockPost.mockResolvedValue({ id: 'job-1' });
    await copernicusApi.createJob(
      'lake-1',
      '2026-11-26',
      '2026-12-02',
      'key-1'
    );
    expect(mockPost).toHaveBeenCalledWith(
      'lakes/lake-1/satellite-jobs',
      { start_date: '2026-11-26', end_date: '2026-12-02' },
      { headers: { 'X-Idempotency-Key': 'key-1' } }
    );

    mockGet.mockResolvedValue({
      items: [
        { id: 'a', source: 'satellite_acquisition' },
        { id: 'b', source: null },
      ],
    });
    const items = await copernicusApi.satelliteEstimates('lake-1');
    expect(mockGet).toHaveBeenCalledWith(
      'lakes/lake-1/estimates?include_satellite=true'
    );
    expect(items.map((item) => item.id)).toEqual(['a']);
  });

  it('traduce los códigos de error del worker', () => {
    expect(describeJobError('station_count_limit')).toMatch(
      /estaciones activas/
    );
    expect(describeJobError('otro_codigo')).toBe(
      'Error del proceso (otro_codigo).'
    );
    expect(describeJobError(null)).toBe('');
  });
});
