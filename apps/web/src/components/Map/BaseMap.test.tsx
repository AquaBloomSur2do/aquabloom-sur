import '@testing-library/jest-dom/vitest';
import { act, cleanup, render } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import type { Feature, Geometry } from 'geojson';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// MapLibre necesita WebGL: se reemplaza por un mapa falso que registra las llamadas.
const mapInstances: FakeMap[] = [];

class FakeMap {
  handlers = new Map<string, Array<() => void>>();
  sources = new Map<string, { setData: ReturnType<typeof vi.fn> }>();
  fitBounds = vi.fn();
  addControl = vi.fn();
  addLayer = vi.fn();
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

  addSource(id: string) {
    this.sources.set(id, { setData: vi.fn() });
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
