import circle from '@turf/circle';
import {
  Map as MapLibreMap,
  Marker,
  NavigationControl,
  type FilterSpecification,
  type GeoJSONSource,
  type StyleSpecification,
} from 'maplibre-gl';
import 'maplibre-gl/dist/maplibre-gl.css';

import '../lib/maplibre';
import { useEffect, useRef, useState } from 'react';

import type { PlotCollection, VillageMap } from '../api/lookup';

export interface LayerVisibility {
  basemap: boolean;
  cadastral: boolean;
  plots: boolean;
  labels: boolean;
}

export interface UserLocation {
  lat: number;
  lng: number;
  accuracy: number;
}

export interface MapViewProps {
  villageMap: VillageMap;
  plots: PlotCollection;
  selectedPlotId: string | null;
  onSelectPlot: (plotId: string) => void;
  user: UserLocation | null;
  layers: LayerVisibility;
}

// Public OSM tiles are for light use only (see tile usage policy); production deployments
// should set VITE_BASEMAP_TILES to a self-hosted or contracted tile service.
const BASEMAP_TILES =
  (import.meta.env.VITE_BASEMAP_TILES as string | undefined) ?? 'https://tile.openstreetmap.org/{z}/{x}/{y}.png';
const BASEMAP_ATTRIBUTION = '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors';
export const LABEL_MIN_ZOOM = 17;
const MAX_LABELS = 400;
const EMPTY: GeoJSON.FeatureCollection = { type: 'FeatureCollection', features: [] };

function baseStyle(villageMap: VillageMap, plots: PlotCollection): StyleSpecification {
  const style: StyleSpecification = {
    version: 8,
    sources: {
      basemap: { type: 'raster', tiles: [BASEMAP_TILES], tileSize: 256, maxzoom: 19, attribution: BASEMAP_ATTRIBUTION },
      plots: { type: 'geojson', data: plots, promoteId: 'plot_id' },
      'user-accuracy': { type: 'geojson', data: EMPTY },
      'user-point': { type: 'geojson', data: EMPTY },
    },
    layers: [
      { id: 'background', type: 'background', paint: { 'background-color': '#f1f5f9' } },
      { id: 'basemap', type: 'raster', source: 'basemap' },
    ],
  };
  if (villageMap.image) {
    style.sources.cadastral = {
      type: 'image',
      url: villageMap.image.url,
      coordinates: villageMap.image.coordinates as [[number, number], [number, number], [number, number], [number, number]],
    };
    style.layers.push({ id: 'cadastral', type: 'raster', source: 'cadastral', paint: { 'raster-opacity': 0.85 } });
  }
  style.layers.push(
    { id: 'plots-fill', type: 'fill', source: 'plots', paint: { 'fill-color': '#22c55e', 'fill-opacity': 0.12 } },
    { id: 'plots-line', type: 'line', source: 'plots', paint: { 'line-color': '#14532d', 'line-width': 1.2 } },
    {
      id: 'plot-selected-fill',
      type: 'fill',
      source: 'plots',
      filter: ['==', ['get', 'plot_id'], ''],
      paint: { 'fill-color': '#facc15', 'fill-opacity': 0.45 },
    },
    {
      id: 'plot-selected-line',
      type: 'line',
      source: 'plots',
      filter: ['==', ['get', 'plot_id'], ''],
      paint: { 'line-color': '#a16207', 'line-width': 3 },
    },
    {
      id: 'user-accuracy',
      type: 'fill',
      source: 'user-accuracy',
      paint: { 'fill-color': '#3b82f6', 'fill-opacity': 0.15, 'fill-outline-color': '#1d4ed8' },
    },
    {
      id: 'user-point',
      type: 'circle',
      source: 'user-point',
      paint: { 'circle-radius': 6, 'circle-color': '#1d4ed8', 'circle-stroke-color': '#fff', 'circle-stroke-width': 2 },
    },
  );
  return style;
}

function userData(user: UserLocation | null): [GeoJSON.FeatureCollection, GeoJSON.FeatureCollection] {
  if (!user) return [EMPTY, EMPTY];
  const point: GeoJSON.Feature = { type: 'Feature', properties: {}, geometry: { type: 'Point', coordinates: [user.lng, user.lat] } };
  const ring = circle([user.lng, user.lat], user.accuracy, { units: 'meters', steps: 64 });
  return [{ type: 'FeatureCollection', features: [ring] }, { type: 'FeatureCollection', features: [point] }];
}

const VISIBILITY_LAYERS: Record<keyof LayerVisibility, string[]> = {
  basemap: ['basemap'],
  cadastral: ['cadastral'],
  plots: ['plots-fill', 'plots-line'],
  labels: [],
};

export function MapView({ villageMap, plots, selectedPlotId, onSelectPlot, user, layers }: MapViewProps) {
  const container = useRef<HTMLDivElement>(null);
  const mapRef = useRef<MapLibreMap | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [failed, setFailed] = useState(false);
  const onSelectRef = useRef(onSelectPlot);
  useEffect(() => {
    onSelectRef.current = onSelectPlot;
  }, [onSelectPlot]);
  const labelsRef = useRef<{ visible: boolean; markers: Marker[] }>({ visible: layers.labels, markers: [] });

  // Create the map once per published version.
  useEffect(() => {
    if (!container.current) return;
    let map: MapLibreMap;
    try {
      map = new MapLibreMap({
        container: container.current,
        style: baseStyle(villageMap, plots),
        bounds: villageMap.bbox,
        fitBoundsOptions: { padding: 24 },
        maxZoom: 21,
        attributionControl: { compact: true },
      });
    } catch {
      // MapLibre throws synchronously when WebGL is unavailable; report it after this effect.
      queueMicrotask(() => {
        setFailed(true);
      });
      return;
    }
    mapRef.current = map;
    map.addControl(new NavigationControl({ showCompass: false }), 'top-right');
    map.on('load', () => {
      setLoaded(true);
    });
    map.on('click', 'plots-fill', (e) => {
      const id = e.features?.[0]?.properties.plot_id as string | undefined;
      if (id) onSelectRef.current(id);
    });
    map.on('mouseenter', 'plots-fill', () => {
      map.getCanvas().style.cursor = 'pointer';
    });
    map.on('mouseleave', 'plots-fill', () => {
      map.getCanvas().style.cursor = '';
    });

    // Khasra labels as DOM markers (no glyph server needed), only at close zoom and
    // only for plots in view.
    const refreshLabels = () => {
      const state = labelsRef.current;
      state.markers.forEach((m) => m.remove());
      state.markers = [];
      if (!state.visible || map.getZoom() < LABEL_MIN_ZOOM) return;
      const bounds = map.getBounds();
      for (const f of plots.features) {
        if (state.markers.length >= MAX_LABELS) break;
        const [lng, lat] = f.properties.label_point;
        if (!bounds.contains([lng, lat])) continue;
        const el = document.createElement('div');
        el.className = 'khasra-label';
        el.textContent = f.properties.khasra_number;
        state.markers.push(new Marker({ element: el }).setLngLat([lng, lat]).addTo(map));
      }
    };
    map.on('moveend', refreshLabels);
    map.on('load', refreshLabels);
    (map as MapLibreMap & { refreshLabels?: () => void }).refreshLabels = refreshLabels;

    const labelState = labelsRef.current;
    return () => {
      labelState.markers.forEach((m) => m.remove());
      map.remove();
      mapRef.current = null;
      setLoaded(false);
    };
  }, [villageMap, plots]);

  // Selection highlight + zoom to the selected plot.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !loaded) return;
    const filter: FilterSpecification = ['==', ['get', 'plot_id'], selectedPlotId ?? ''];
    map.setFilter('plot-selected-fill', filter);
    map.setFilter('plot-selected-line', filter);
    const feature = plots.features.find((f) => f.properties.plot_id === selectedPlotId);
    if (feature) {
      const coords = (feature.geometry.type === 'Polygon' ? [feature.geometry.coordinates] : feature.geometry.coordinates)
        .flat(2) as [number, number][];
      const lngs = coords.map((c) => c[0]);
      const lats = coords.map((c) => c[1]);
      map.fitBounds(
        [Math.min(...lngs), Math.min(...lats), Math.max(...lngs), Math.max(...lats)],
        { padding: 60, maxZoom: 19, duration: 500 },
      );
    }
  }, [selectedPlotId, loaded, plots]);

  // User position and accuracy circle.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !loaded) return;
    const [ring, point] = userData(user);
    void map.getSource<GeoJSONSource>('user-accuracy')?.setData(ring);
    void map.getSource<GeoJSONSource>('user-point')?.setData(point);
  }, [user, loaded]);

  // Layer visibility.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !loaded) return;
    for (const [key, ids] of Object.entries(VISIBILITY_LAYERS) as [keyof LayerVisibility, string[]][]) {
      for (const id of ids) {
        if (map.getLayer(id)) map.setLayoutProperty(id, 'visibility', layers[key] ? 'visible' : 'none');
      }
    }
    labelsRef.current.visible = layers.labels;
    (map as MapLibreMap & { refreshLabels?: () => void }).refreshLabels?.();
  }, [layers, loaded]);

  if (failed) {
    return (
      <div role="alert" className="flex h-full items-center justify-center bg-slate-100 p-4 text-center text-sm">
        The map cannot be displayed on this device (WebGL is unavailable). Plot search and details still work.
      </div>
    );
  }
  return <div ref={container} data-testid="map" className="h-full w-full" aria-label="Cadastral map" role="region" />;
}
