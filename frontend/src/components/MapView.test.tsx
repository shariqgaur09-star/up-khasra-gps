import { act, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { PlotCollection, VillageMap } from '../api/lookup';
import { FakeMap, FakeMarker } from '../test/fakeMaplibre';
import { MapView, type LayerVisibility } from './MapView';

vi.mock('maplibre-gl', async () => (await import('../test/fakeMaplibre')).maplibreMock);

// SYNTHETIC test geometry near 81°E on the equator.
const villageMap: VillageMap = {
  village_id: 'SYNTHETIC-DEMO-VILLAGE',
  map_version: { map_version_id: 'v1', version_number: 1, published_at: null },
  bbox: [81, 0.008, 81.004, 0.009],
  plots_url: '/api/v1/villages/SYNTHETIC-DEMO-VILLAGE/plots',
  image: {
    url: '/api/v1/villages/SYNTHETIC-DEMO-VILLAGE/map/image?v=v1',
    coordinates: [[81, 0.009], [81.004, 0.009], [81.004, 0.008], [81, 0.008]],
  },
  source_crs: 'EPSG:32644',
  map_accuracy: { georeference_rmse_m: 0.4, checkpoint_rmse_m: 0.6, plots_human_verified: true, official_record_verified: false },
  attribution: 'test',
};

const plots: PlotCollection = {
  type: 'FeatureCollection',
  map_version_id: 'v1',
  version_number: 1,
  features: [
    {
      type: 'Feature',
      id: 'p1',
      geometry: { type: 'Polygon', coordinates: [[[81, 0.008], [81.001, 0.008], [81.001, 0.009], [81, 0.009], [81, 0.008]]] },
      properties: { plot_id: 'p1', khasra_number: 'SYN-1', area_sq_m: 100, label_point: [81.0005, 0.0085] },
    },
  ],
};

const allLayers: LayerVisibility = { basemap: true, cadastral: true, plots: true, labels: true };

function renderMap(props: Partial<Parameters<typeof MapView>[0]> = {}) {
  const onSelectPlot = vi.fn();
  const utils = render(
    <MapView villageMap={villageMap} plots={plots} selectedPlotId={null} onSelectPlot={onSelectPlot} user={null} layers={allLayers} {...props} />,
  );
  const map = FakeMap.instances.at(-1);
  if (!map) throw new Error('map not created');
  return { ...utils, map, onSelectPlot };
}

beforeEach(() => {
  FakeMap.instances = [];
});

describe('MapView', () => {
  it('builds the style with basemap, cadastral image, plots and user layers and fits the village', () => {
    const { map } = renderMap();
    const style = map.style;
    expect(Object.keys(style.sources)).toEqual(
      expect.arrayContaining(['basemap', 'cadastral', 'plots', 'user-accuracy', 'user-point']),
    );
    expect(style.sources.cadastral).toMatchObject({ type: 'image', coordinates: villageMap.image?.coordinates });
    expect(style.layers.map((l) => l.id)).toEqual(
      expect.arrayContaining(['basemap', 'cadastral', 'plots-fill', 'plot-selected-fill', 'user-point']),
    );
    expect(map.options.bounds).toEqual(villageMap.bbox);
  });

  it('omits the cadastral layer for vector-only maps', () => {
    const { map } = renderMap({ villageMap: { ...villageMap, image: null } });
    expect(map.style.sources).not.toHaveProperty('cadastral');
  });

  it('selects a plot when it is clicked', () => {
    const { map, onSelectPlot } = renderMap();
    act(() => {
      map.fire('click', 'plots-fill', { features: [{ properties: { plot_id: 'p1' } }] });
    });
    expect(onSelectPlot).toHaveBeenCalledWith('p1');
  });

  it('highlights and zooms to the selected plot once loaded', () => {
    const { map } = renderMap({ selectedPlotId: 'p1' });
    act(() => {
      map.fire('load');
    });
    expect(map.setFilter).toHaveBeenCalledWith('plot-selected-fill', ['==', ['get', 'plot_id'], 'p1']);
    expect(map.fitBounds).toHaveBeenCalledWith([81, 0.008, 81.001, 0.009], expect.objectContaining({ maxZoom: 19 }));
  });

  it('draws the GPS position with an accuracy circle', () => {
    const { map } = renderMap({ user: { lat: 0.0085, lng: 81.0005, accuracy: 12 } });
    act(() => {
      map.fire('load');
    });
    const point = map.getSource('user-point')?.setData.mock.calls.at(-1)?.[0] as GeoJSON.FeatureCollection;
    expect(point.features[0]?.geometry).toEqual({ type: 'Point', coordinates: [81.0005, 0.0085] });
    const ring = map.getSource('user-accuracy')?.setData.mock.calls.at(-1)?.[0] as GeoJSON.FeatureCollection;
    expect(ring.features[0]?.geometry.type).toBe('Polygon');
  });

  it('toggles layer visibility and labels', () => {
    const { map, rerender, onSelectPlot } = renderMap();
    act(() => {
      map.fire('load');
    });
    expect(screen.getByText('SYN-1')).toHaveClass('khasra-label');

    rerender(
      <MapView villageMap={villageMap} plots={plots} selectedPlotId={null} onSelectPlot={onSelectPlot} user={null}
        layers={{ ...allLayers, cadastral: false, labels: false }} />,
    );
    expect(map.setLayoutProperty).toHaveBeenCalledWith('cadastral', 'visibility', 'none');
    expect(screen.queryByText('SYN-1')).not.toBeInTheDocument();
  });

  it('hides labels when zoomed out', () => {
    const { map } = renderMap();
    map.zoom = 14;
    act(() => {
      map.fire('load');
    });
    expect(FakeMarker.live).toBe(0);
  });

  it('shows a fallback when WebGL is unavailable', async () => {
    FakeMap.failNext = true;
    render(<MapView villageMap={villageMap} plots={plots} selectedPlotId={null} onSelectPlot={vi.fn()} user={null} layers={allLayers} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('WebGL is unavailable');
  });
});
