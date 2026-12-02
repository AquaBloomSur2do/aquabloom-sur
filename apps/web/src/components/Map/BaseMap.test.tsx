import '@testing-library/jest-dom/vitest';
import { act, cleanup, render } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import type { Feature, Geometry } from 'geojson';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { MapImageOverlay } from '../../types/copernicus';

// MapLibre necesita WebGL: se reemplaza por un mapa falso que registra las llamadas.
const mapInstances: FakeMap[] = [];

interface FakeSource {
  setData: ReturnType<typeof vi.fn>;
  updateImage: ReturnType<typeof vi.fn>;
  spec?: Record<string, unknown>;
}

class FakeMap {
  handlers = new Map<string, Array<() => void>>();
  sources = new Map<string, FakeSource>();
  layers: Array<{ id: string; beforeId?: string }> = [];
  paint = new Map<string, unknown>();
  fitBounds = vi.fn();
  addControl = vi.fn();
  addLayer = vi.fn((layer: { id: string }, beforeId?: string) => {
    const index = beforeId ? this.layers.findIndex((item) => item.id === beforeId) : -1;
    const entry = { id: layer.id, beforeId };
    if (index >= 0) this.layers.splice(index, 0, entry);
    else this.layers.push(entry);
  });
  remove = vi.fn();

  constructor() {
    mapInstances.push(this);
  }

  on(event: string, ...args: unknown[]) {
    const handler = args[args.length - 1] as () => void;
    this.handlers.set(event, [...(this.handlers.get(event) ?? []), handler]);
  }

  off() {}

  getSource(id: string) {
    return this.sources.get(id);
  }

  addSource(id: string, spec?: Record<string, unknown>) {
    this.sources.set(id, { setData: vi.fn(), updateImage: vi.fn(), spec });
  }

  removeSource(id: string) {
    this.sources.delete(id);
  }

  getLayer(id: string) {
    return this.layers.find((layer) => layer.id === id);
  }

  removeLayer(id: string) {
    this.layers = this.layers.filter((layer) => layer.id !== id);
  }

  setPaintProperty(layerId: string, property: string, value: unknown) {
    this.paint.set(`${layerId}.${property}`, value);
  }

  getCanvas() {
    return { style: {} as CSSStyleDeclaration };
  }

  emitLoad() {
    this.handlers.get('load')?.forEach((handler) => handler());
  }
}

vi.mock('maplibre-gl', () => ({
  Map: FakeMap,
  NavigationControl: class {},
  ScaleControl: class {},
  Popup: class {},
}));
vi.mock('maplibre-gl/dist/maplibre-gl.css', () => ({}));

const { default: BaseMap } = await import('./BaseMap');

const lakePolygon = (offset = 0): Feature<Geometry> => ({
  type: 'Feature',
  geometry: {
    type: 'Polygon',
    coordinates: [
      [
        [-72.3 + offset, -39.3],
        [-72.0 + offset, -39.3],
        [-72.0 + offset, -39.1],
        [-72.3 + offset, -39.3],
      ],
    ],
  },
  properties: { id: 'lago-1', nombre: 'Lago de prueba' },
});

function renderMap(geometries: Feature<Geometry>) {
  const view = render(
    <MemoryRouter>
      <BaseMap geometries={geometries} />
    </MemoryRouter>,
  );
  const map = mapInstances[0];
  act(() => map.emitLoad());
  return {
    map,
    rerenderWith: (next: Feature<Geometry>) =>
      view.rerender(
        <MemoryRouter>
          <BaseMap geometries={next} />
        </MemoryRouter>,
      ),
  };
}

describe('BaseMap: encuadre de la geometría', () => {
  beforeEach(() => {
    mapInstances.length = 0;
    vi.stubGlobal('WebGL2RenderingContext', class {});
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(
      {} as RenderingContext,
    );
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('encuadra la geometría al cargar el mapa', () => {
    const { map } = renderMap(lakePolygon());

    expect(map.fitBounds).toHaveBeenCalledTimes(1);
    expect(map.fitBounds.mock.calls[0][0]).toEqual([
      [-72.3, -39.3],
      [-72.0, -39.1],
    ]);
  });

  it('no vuelve a encuadrar ni a redibujar si un re-render trae la misma geometría', () => {
    const { map, rerenderWith } = renderMap(lakePolygon());
    const source = map.getSource('base-map-geometries');

    // Objeto NUEVO con el mismo contenido (lo que hacía LakeDetail en cada render).
    rerenderWith(lakePolygon());
    rerenderWith(lakePolygon());

    expect(map.fitBounds).toHaveBeenCalledTimes(1);
    expect(source?.setData).not.toHaveBeenCalled();
  });

  it('encuadra y redibuja cuando la geometría cambia de verdad', () => {
    const { map, rerenderWith } = renderMap(lakePolygon());
    const source = map.getSource('base-map-geometries');

    rerenderWith(lakePolygon(0.5));

    expect(map.fitBounds).toHaveBeenCalledTimes(2);
    expect(source?.setData).toHaveBeenCalledTimes(1);
    expect(map.fitBounds.mock.calls[1][0]).toEqual([
      [-71.8, -39.3],
      [-71.5, -39.1],
    ]);
  });
});

const overlay = (url: string, opacity = 0.9): MapImageOverlay => ({
  url,
  bounds: [-72.3, -39.33, -72.0, -39.2],
  opacity,
});

describe('BaseMap: imagen satelital sobre el lago', () => {
  beforeEach(() => {
    mapInstances.length = 0;
    vi.stubGlobal('WebGL2RenderingContext', class {});
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(
      {} as RenderingContext,
    );
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  function renderWithOverlay(initial: MapImageOverlay | null) {
    const geometry = lakePolygon();
    const view = render(
      <MemoryRouter>
        <BaseMap geometries={geometry} overlay={initial} />
      </MemoryRouter>,
    );
    const map = mapInstances[0];
    act(() => map.emitLoad());
    return {
      map,
      rerenderWith: (next: MapImageOverlay | null) =>
        view.rerender(
          <MemoryRouter>
            <BaseMap geometries={geometry} overlay={next} />
          </MemoryRouter>,
        ),
    };
  }

  it('dibuja la imagen georreferenciada bajo el relleno del lago y lo deja transparente', () => {
    const { map } = renderWithOverlay(overlay('blob:escena-1'));

    const source = map.getSource('base-map-overlay');
    expect(source?.spec).toEqual({
      type: 'image',
      url: 'blob:escena-1',
      coordinates: [
        [-72.3, -39.2],
        [-72.0, -39.2],
        [-72.0, -39.33],
        [-72.3, -39.33],
      ],
    });
    const ids = map.layers.map((layer) => layer.id);
    expect(ids.indexOf('base-map-overlay-raster')).toBeLessThan(
      ids.indexOf('base-map-geometries-fill'),
    );
    expect(map.paint.get('base-map-geometries-fill.fill-opacity')).toBe(0);
    expect(map.paint.get('base-map-overlay-raster.raster-opacity')).toBe(0.9);
  });

  it('cambia la imagen y la opacidad sin recrear la capa, y la quita con null', () => {
    const { map, rerenderWith } = renderWithOverlay(overlay('blob:escena-1'));
    const source = map.getSource('base-map-overlay');

    rerenderWith(overlay('blob:escena-2', 0.5));
    expect(source?.updateImage).toHaveBeenCalledWith(
      expect.objectContaining({ url: 'blob:escena-2' }),
    );
    expect(map.paint.get('base-map-overlay-raster.raster-opacity')).toBe(0.5);
    expect(map.layers.filter((layer) => layer.id === 'base-map-overlay-raster')).toHaveLength(1);

    rerenderWith(null);
    expect(map.getSource('base-map-overlay')).toBeUndefined();
    expect(map.getLayer('base-map-overlay-raster')).toBeUndefined();
    expect(map.paint.get('base-map-geometries-fill.fill-opacity')).toBe(0.24);
  });
});
