import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '../../services/apiClient';
import type { PreviewSceneList } from '../../types/copernicus';
import { CopernicusPreviewPanel } from './CopernicusPreviewPanel';

const { previewScenes, fetchPreviewImage } = vi.hoisted(() => ({
  previewScenes: vi.fn(),
  fetchPreviewImage: vi.fn(),
}));

vi.mock('../../services/copernicus', async (importOriginal) => {
  const original =
    await importOriginal<typeof import('../../services/copernicus')>();
  return {
    ...original,
    copernicusApi: { ...original.copernicusApi, previewScenes },
    fetchPreviewImage,
  };
});

const SCENE_A =
  'S2B_MSIL2A_20261128T143741_N0513_R096_T18HYB_20261128T174610.SAFE';
const SCENE_B =
  'S2C_MSIL2A_20261123T143739_N0513_R096_T18HYB_20261123T180001.SAFE';

const sceneList = (items = [SCENE_A, SCENE_B]): PreviewSceneList => ({
  lake_id: 'lake-1',
  bounds: [-72.3, -39.33, -72.0, -39.2],
  items: items.map((scene_id, index) => ({
    scene_id,
    acquired_at: index === 0 ? '2026-11-28T14:53:49Z' : '2026-11-23T14:47:00Z',
    cloud_cover: index === 0 ? 4.03 : null,
  })),
  kinds: ['true_color', 'ndci'],
  ndci_legend: [
    { value: -0.2, color: '#313695' },
    { value: 0.4, color: '#a50026' },
  ],
  notice: 'Vista para orientarse: no es una medición.',
});

describe('CopernicusPreviewPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('busca escenas y dibuja la elegida sobre el mapa, en color real o NDCI', async () => {
    const user = userEvent.setup();
    previewScenes.mockResolvedValue(sceneList());
    fetchPreviewImage
      .mockResolvedValueOnce('blob:color-real')
      .mockResolvedValueOnce('blob:ndci');
    const onOverlayChange = vi.fn();

    render(
      <CopernicusPreviewPanel
        lakeId="lake-1"
        onOverlayChange={onOverlayChange}
      />
    );
    await user.click(screen.getByRole('button', { name: 'Buscar escenas' }));

    expect(previewScenes).toHaveBeenCalledWith(
      'lake-1',
      expect.any(String),
      expect.any(String)
    );
    expect(
      await screen.findByText('Nubosidad de la escena: 4%')
    ).toBeInTheDocument();
    expect(screen.getByText('Nubosidad no informada')).toBeInTheDocument();

    await user.click(screen.getByText(SCENE_A).closest('button')!);
    expect(fetchPreviewImage).toHaveBeenCalledWith(
      'lake-1',
      SCENE_A,
      'true_color'
    );
    await waitFor(() =>
      expect(onOverlayChange).toHaveBeenLastCalledWith({
        url: 'blob:color-real',
        bounds: [-72.3, -39.33, -72.0, -39.2],
        opacity: 0.9,
      })
    );
    expect(screen.queryByLabelText('Leyenda NDCI')).not.toBeInTheDocument();

    await user.click(screen.getByRole('radio', { name: 'NDCI (clorofila)' }));
    expect(fetchPreviewImage).toHaveBeenLastCalledWith(
      'lake-1',
      SCENE_A,
      'ndci'
    );
    await waitFor(() =>
      expect(onOverlayChange).toHaveBeenLastCalledWith(
        expect.objectContaining({ url: 'blob:ndci' })
      )
    );
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:color-real');
    expect(screen.getByLabelText('Leyenda NDCI')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Quitar del mapa' }));
    expect(onOverlayChange).toHaveBeenLastCalledWith(null);
  });

  it('muestra el mensaje de la API cuando Copernicus no está habilitado', async () => {
    const user = userEvent.setup();
    previewScenes.mockRejectedValue(
      new ApiError({
        message:
          'La vista satelital de Copernicus no está habilitada en este servidor.',
        status: 503,
      })
    );

    render(
      <CopernicusPreviewPanel lakeId="lake-1" onOverlayChange={vi.fn()} />
    );
    await user.click(screen.getByRole('button', { name: 'Buscar escenas' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'no está habilitada'
    );
  });

  it('avisa cuando no hay pasadas en el período y cuando se agota el cupo de imágenes por hora', async () => {
    const user = userEvent.setup();
    previewScenes.mockResolvedValueOnce(sceneList([]));
    render(
      <CopernicusPreviewPanel lakeId="lake-1" onOverlayChange={vi.fn()} />
    );

    await user.click(screen.getByRole('button', { name: 'Buscar escenas' }));
    expect(
      await screen.findByText(/no tiene pasadas de Sentinel-2/)
    ).toBeInTheDocument();

    previewScenes.mockResolvedValueOnce(sceneList());
    fetchPreviewImage.mockRejectedValueOnce(
      new ApiError({
        message: 'Demasiados intentos. Vuelve a intentarlo más tarde.',
        status: 429,
      })
    );
    await user.click(screen.getByRole('button', { name: 'Buscar escenas' }));
    await user.click((await screen.findByText(SCENE_B)).closest('button')!);
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Demasiados intentos'
    );
  });

  it('quita la capa del mapa y libera la imagen al salir de la página', async () => {
    const user = userEvent.setup();
    previewScenes.mockResolvedValue(sceneList());
    fetchPreviewImage.mockResolvedValue('blob:color-real');
    const onOverlayChange = vi.fn();

    const view = render(
      <CopernicusPreviewPanel
        lakeId="lake-1"
        onOverlayChange={onOverlayChange}
      />
    );
    await user.click(screen.getByRole('button', { name: 'Buscar escenas' }));
    await user.click((await screen.findByText(SCENE_A)).closest('button')!);
    await waitFor(() =>
      expect(onOverlayChange).toHaveBeenLastCalledWith(
        expect.objectContaining({ url: 'blob:color-real' })
      )
    );

    view.unmount();
    expect(onOverlayChange).toHaveBeenLastCalledWith(null);
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:color-real');
  });
});
