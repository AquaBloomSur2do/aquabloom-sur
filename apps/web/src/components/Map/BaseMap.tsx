import { useEffect, useRef, useState } from 'react';
import {
  Map as MapLibreMap,
  NavigationControl,
  Popup,
  ScaleControl,
  type GeoJSONSource,
  type ImageSource,
  type LngLatLike,
  type MapLayerMouseEvent,
} from 'maplibre-gl';
import { useNavigate } from 'react-router-dom';
import type { Feature, FeatureCollection, Geometry } from 'geojson';
import 'maplibre-gl/dist/maplibre-gl.css';
import type { MapImageOverlay } from '../../types/copernicus';

export interface BaseMapProps {
  center?: LngLatLike;
  zoom?: number;
  geometries?: FeatureCollection<Geometry> | Feature<Geometry | null>;
  interactive?: boolean;
  /** Imagen georreferenciada bajo el contorno (p. ej. la vista Sentinel-2). */
  overlay?: MapImageOverlay | null;
}

const initialCenter: LngLatLike = [-72.3316, -39.8142];

// Recorre las coordenadas de cualquier geometría GeoJSON y devuelve su caja.
function collectBounds(
  value: unknown,
  box: [number, number, number, number] = [Infinity, Infinity, -Infinity, -Infinity],
): [number, number, number, number] {
  if (Array.isArray(value)) {
    if (value.length >= 2 && typeof value[0] === 'number' && typeof value[1] === 'number') {
      box[0] = Math.min(box[0], value[0]);
      box[1] = Math.min(box[1], value[1]);
      box[2] = Math.max(box[2], value[0]);
      box[3] = Math.max(box[3], value[1]);
    } else {
      value.forEach((item) => collectBounds(item, box));
    }
  } else if (value && typeof value === 'object') {
    const node = value as { coordinates?: unknown; geometry?: unknown; features?: unknown; geometries?: unknown };
    collectBounds(node.coordinates ?? node.geometry ?? node.features ?? node.geometries, box);
  }
  return box;
}
const sourceId = 'base-map-geometries';
const overlaySourceId = 'base-map-overlay';
const LAKE_FILL_OPACITY = 0.24;

export default function BaseMap({
  center = initialCenter,
  zoom = 8,
  geometries,
  interactive = true,
  overlay = null,
}: BaseMapProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<MapLibreMap | null>(null);
  // Última geometría dibujada (JSON). Solo se llama a setData y fitBounds cuando
  // cambia: un re-render con la misma geometría no debe descartar el zoom del usuario.
  const renderedGeometryRef = useRef<string | null>(null);
  const [mapLoaded, setMapLoaded] = useState(false);
  const navigate = useNavigate();

  useEffect(() => {
    if (!containerRef.current) return;
    const supportCanvas = document.createElement('canvas');
    if (
      typeof WebGL2RenderingContext === 'undefined' ||
      !supportCanvas.getContext('webgl2')
    ) {
      const fallback = document.createElement('p');
      fallback.setAttribute('role', 'status');
      fallback.style.cssText = 'margin:0;padding:1rem;color:#475569';
      fallback.textContent = 'El mapa no está disponible en este dispositivo.';
      containerRef.current.append(fallback);
      return () => fallback.remove();
    }

    const map = new MapLibreMap({
      container: containerRef.current,
      center,
      zoom,
      style: {
        version: 8,
        sources: {
          openstreetmap: {
            type: 'raster',
            tiles: ['https://tile.openstreetmap.org/{z}/{x}/{y}.png'],
            tileSize: 256,
            attribution: '&copy; OpenStreetMap contributors',
          },
        },
        layers: [
          {
            id: 'openstreetmap',
            type: 'raster',
            source: 'openstreetmap',
          },
        ],
      },
    });

    mapRef.current = map;
    map.addControl(new NavigationControl(), 'top-right');
    map.addControl(new ScaleControl({ unit: 'metric' }), 'bottom-left');

    const handleLoad = () => setMapLoaded(true);
    map.on('load', handleLoad);

    return () => {
      map.off('load', handleLoad);
      map.remove();
      mapRef.current = null;
      renderedGeometryRef.current = null;
      setMapLoaded(false);
    };
  }, [center, zoom]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapLoaded || !geometries) return;

    const mapData = geometries as Parameters<GeoJSONSource['setData']>[0];
    const geometryKey = JSON.stringify(geometries);
    const geometryChanged = geometryKey !== renderedGeometryRef.current;
    renderedGeometryRef.current = geometryKey;
    const existingSource = map.getSource(sourceId);

    if (existingSource) {
      if (geometryChanged) {
        (existingSource as GeoJSONSource).setData(mapData);
      }
    } else {
      map.addSource(sourceId, { type: 'geojson', data: mapData });

      map.addLayer({
        id: `${sourceId}-fill`,
        type: 'fill',
        source: sourceId,
        paint: {
          'fill-color': '#168a83',
          'fill-opacity': LAKE_FILL_OPACITY,
        },
      });
      map.addLayer({
        id: `${sourceId}-line`,
        type: 'line',
        source: sourceId,
        paint: {
          'line-color': '#086c67',
          'line-width': 2,
        },
      });
      map.addLayer({
        id: `${sourceId}-point`,
        type: 'circle',
        source: sourceId,
        paint: {
          'circle-radius': 5,
          'circle-color': '#e76f51',
          'circle-stroke-color': '#ffffff',
          'circle-stroke-width': 1.5,
        },
      });
    }

    const [minX, minY, maxX, maxY] = collectBounds(geometries);
    if (geometryChanged && Number.isFinite(minX) && Number.isFinite(maxY)) {
      map.fitBounds(
        [
          [minX, minY],
          [maxX, maxY],
        ],
        { padding: 48, maxZoom: 13, duration: 0 },
      );
    }

    if (!interactive) return;

    const handleFeatureClick = (e: MapLayerMouseEvent) => {
      if (!e.features || e.features.length === 0) return;

      const properties = e.features[0].properties;
      const name = properties.nombre || 'Sin nombre';
      const id = properties.id;

      const htmlContent = `
        <div style="display: flex; flex-direction: column; gap: 8px; font-family: sans-serif;">
          <h3 style="margin: 0; font-size: 16px; font-weight: bold; color: #111827;">${name}</h3>
          <button id="btn-detail-${id}" style="color: #2563eb; text-decoration: underline; background: none; border: none; padding: 0; text-align: left; cursor: pointer; font-size: 14px;">
            Ver detalle completo
          </button>
        </div>
      `;

      const popup = new Popup({ closeButton: true, closeOnClick: true })
        .setLngLat(e.lngLat)
        .setHTML(htmlContent)
        .addTo(map);

      document
        .getElementById(`btn-detail-${id}`)
        ?.addEventListener('click', () => {
          navigate(`/lakes/${id}`);
          popup.remove();
        });
    };

    const setCursorPointer = () => {
      map.getCanvas().style.cursor = 'pointer';
    };
    const resetCursor = () => {
      map.getCanvas().style.cursor = '';
    };

    const interactiveLayers = [`${sourceId}-fill`, `${sourceId}-point`];
    interactiveLayers.forEach((layerId) => {
      map.on('click', layerId, handleFeatureClick);
      map.on('mouseenter', layerId, setCursorPointer);
      map.on('mouseleave', layerId, resetCursor);
    });

    return () => {
      interactiveLayers.forEach((layerId) => {
        map.off('click', layerId, handleFeatureClick);
        map.off('mouseenter', layerId, setCursorPointer);
        map.off('mouseleave', layerId, resetCursor);
      });
    };
  }, [geometries, interactive, mapLoaded, navigate]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapLoaded) return;
    const layerId = `${overlaySourceId}-raster`;
    const fillId = `${sourceId}-fill`;
    // Con una imagen encima, el relleno del lago queda transparente (solo el contorno).
    if (map.getLayer(fillId)) {
      map.setPaintProperty(fillId, 'fill-opacity', overlay ? 0 : LAKE_FILL_OPACITY);
    }
    if (!overlay) {
      if (map.getLayer(layerId)) map.removeLayer(layerId);
      if (map.getSource(overlaySourceId)) map.removeSource(overlaySourceId);
      return;
    }
    const [west, south, east, north] = overlay.bounds;
    const coordinates: [[number, number], [number, number], [number, number], [number, number]] = [
      [west, north],
      [east, north],
      [east, south],
      [west, south],
    ];
    const existing = map.getSource(overlaySourceId) as ImageSource | undefined;
    if (existing) {
      existing.updateImage({ url: overlay.url, coordinates });
    } else {
      map.addSource(overlaySourceId, { type: 'image', url: overlay.url, coordinates });
      // Debajo del relleno del lago si ya existe: el contorno queda visible encima.
      const beforeId = map.getLayer(fillId) ? fillId : undefined;
      map.addLayer(
        { id: layerId, type: 'raster', source: overlaySourceId, paint: { 'raster-opacity': overlay.opacity } },
        beforeId,
      );
    }
    map.setPaintProperty(layerId, 'raster-opacity', overlay.opacity);
  }, [mapLoaded, overlay]);

  return (
    <div
      ref={containerRef}
      className="map-container"
      style={{ height: '100%', width: '100%' }}
    />
  );
}
