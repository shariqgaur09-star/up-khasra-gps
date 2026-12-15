import 'fake-indexeddb/auto';

import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { PlotCollection } from '../api/lookup';
import { renderRoute } from '../test/utils';
import { clickToPixel, pixelToDisplay } from './georef';
import { getSaved, listSaved, offlineLookup, removeSaved, saveVillage, syncSaved, type SavedVillage } from './offline';

// SYNTHETIC village near 81°E on the equator: two 0.001° squares side by side.
function square(id: string, number: string, west: number): PlotCollection['features'][number] {
  return {
    type: 'Feature',
    id,
    geometry: { type: 'Polygon', coordinates: [[[west, 0], [west + 0.001, 0], [west + 0.001, 0.001], [west, 0.001], [west, 0]]] },
    properties: { plot_id: id, khasra_number: number, area_sq_m: 12_000, label_point: [west + 0.0005, 0.0005] },
  };
}

function savedVillage(version = 'v1'): SavedVillage {
  return {
    village_id: 'SYNTHETIC-OFFLINE-VILLAGE',
    village: {
      village_id: 'SYNTHETIC-OFFLINE-VILLAGE',
      name: 'Synthetic Offline Village',
      country: 'Synthetic',
      state: { code: 'SYN', name: 'Synthetic' },
      district: { code: 'SYN', name: 'Synthetic District' },
      tehsil: { code: 'SYN', name: 'Synthetic Tehsil' },
      onboarding_status: 'published',
      is_active: true,
      has_published_map: true,
      lgd_code: null,
      aliases: [],
      boundary_available: true,
      published_map_version: null,
      updated_at: '2026-01-01T00:00:00Z',
    },
    map: {
      village_id: 'SYNTHETIC-OFFLINE-VILLAGE',
      map_version: { map_version_id: version, version_number: 1, published_at: null },
      bbox: [81, 0, 81.002, 0.001],
      plots_url: '',
      image: null,
      source_crs: 'EPSG:32644',
      map_accuracy: { georeference_rmse_m: 0.4, checkpoint_rmse_m: 0.6, plots_human_verified: true, official_record_verified: false },
      attribution: '',
    },
    plots: {
      type: 'FeatureCollection',
      map_version_id: version,
      version_number: 1,
      features: [square('a', 'SYN-A', 81), square('b', 'SYN-B', 81.001)],
    },
    saved_at: '2026-01-01T00:00:00.000Z',
  };
}

beforeEach(async () => {
  for (const v of await listSaved()) await removeSaved(v.village_id);
});

describe('offline storage', () => {
  it('saves, reads and removes villages', async () => {
    await saveVillage(savedVillage());
    expect((await listSaved()).map((v) => v.village_id)).toEqual(['SYNTHETIC-OFFLINE-VILLAGE']);
    expect((await getSaved('SYNTHETIC-OFFLINE-VILLAGE'))?.plots.features).toHaveLength(2);
    await removeSaved('SYNTHETIC-OFFLINE-VILLAGE');
    expect(await listSaved()).toEqual([]);
  });

  it('replaces a saved village when a new version is published, otherwise only updates the sync date', async () => {
    await saveVillage(savedVillage('v1'));
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = input as string;
      const body = url.endsWith('/map')
        ? { ...savedVillage('v2').map }
        : url.endsWith('/plots')
          ? savedVillage('v2').plots
          : savedVillage('v2').village;
      return Promise.resolve(new Response(JSON.stringify(body), { status: 200 }));
    });

    const result = await syncSaved();

    expect(result.updated).toEqual(['SYNTHETIC-OFFLINE-VILLAGE']);
    const stored = await getSaved('SYNTHETIC-OFFLINE-VILLAGE');
    expect(stored?.map.map_version.map_version_id).toBe('v2');
    expect(stored?.saved_at).not.toBe('2026-01-01T00:00:00.000Z');
    expect(fetchSpy).toHaveBeenCalledTimes(4);
  });

  it('keeps saved data when synchronisation fails', async () => {
    await saveVillage(savedVillage());
    vi.spyOn(globalThis, 'fetch').mockRejectedValue(new TypeError('offline'));
    expect(await syncSaved()).toEqual({ updated: [], failed: ['SYNTHETIC-OFFLINE-VILLAGE'] });
    expect((await getSaved('SYNTHETIC-OFFLINE-VILLAGE'))?.saved_at).toBe('2026-01-01T00:00:00.000Z');
  });
});

describe('offlineLookup', () => {
  const villages = [savedVillage()];

  it('matches a unique containing plot', () => {
    const r = offlineLookup(0.0005, 81.0005, 3, villages);
    expect(r.status).toBe('match');
    expect(r.candidates.map((c) => c.khasra_number)).toEqual(['SYN-A']);
  });

  it('reports multiple candidates near a shared edge or within accuracy', () => {
    expect(offlineLookup(0.0005, 81.001, 3, villages).status).toBe('multiple_candidates');
    const near = offlineLookup(0.0005, 81.00095, 10, villages); // ~5.6 m from SYN-B
    expect(near.status).toBe('multiple_candidates');
    expect(near.candidates[1]).toMatchObject({ khasra_number: 'SYN-B', contains_point: false });
  });

  it('applies the accuracy bands', () => {
    expect(offlineLookup(0.0005, 81.0002, 30, villages).status).toBe('improve_accuracy');
    expect(offlineLookup(0.0005, 81.0005, 80, villages)).toMatchObject({ status: 'accuracy_too_low', candidates: [] });
  });

  it('returns not_found outside saved maps', () => {
    expect(offlineLookup(10, 10, 5, villages)).toMatchObject({ status: 'not_found', saved: null });
  });
});

describe('LocatePage offline fallback', () => {
  afterEach(() => {
    Reflect.deleteProperty(navigator, 'geolocation');
  });

  it('uses the saved map when the server is unreachable and labels the result', async () => {
    await saveVillage(savedVillage());
    Object.defineProperty(navigator, 'geolocation', {
      configurable: true,
      value: {
        getCurrentPosition: (ok: PositionCallback) => {
          ok({ coords: { latitude: 0.0005, longitude: 81.0005, accuracy: 3 }, timestamp: 0 } as GeolocationPosition);
        },
      },
    });
    vi.spyOn(globalThis, 'fetch').mockRejectedValue(new TypeError('Failed to fetch'));
    vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false); // must not pause the lookup
    renderRoute('/locate');

    await userEvent.click(screen.getByRole('button', { name: 'Use my location' }));

    expect(await screen.findByTestId('khasra-number')).toHaveTextContent('SYN-A');
    expect(screen.getByText(/Offline — result from a map saved on this device/)).toBeInTheDocument();
    expect(screen.getByText(/map version v1/)).toBeInTheDocument();
    expect(screen.getByTestId('offline-saved-at')).toBeInTheDocument();
  });
});

describe('georeferencing pixel mapping', () => {
  it('scales clicks on the preview to raster pixels and back', () => {
    const displayed = { width: 400, height: 300 };
    const raster = { width: 4000, height: 3000 };
    expect(clickToPixel({ x: 100, y: 150 }, displayed, raster)).toEqual({ pixel_x: 1000, pixel_y: 1500 });
    expect(clickToPixel({ x: -5, y: 900 }, displayed, raster)).toEqual({ pixel_x: 0, pixel_y: 3000 });
    expect(pixelToDisplay({ pixel_x: 1000, pixel_y: 1500 }, displayed, raster)).toEqual({ left: 100, top: 150 });
  });
});
