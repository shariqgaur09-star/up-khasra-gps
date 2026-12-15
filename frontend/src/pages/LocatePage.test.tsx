import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { LookupResponse } from '../api/lookup';
import { renderRoute } from '../test/utils';

vi.mock('maplibre-gl', async () => (await import('../test/fakeMaplibre')).maplibreMock);

// SYNTHETIC village and coordinates (81°E on the equator) — not real data.
const village = {
  village_id: 'SYNTHETIC-DEMO-VILLAGE',
  name: 'Synthetic Demo Village',
  country: 'Synthetic',
  state: { code: 'SYN', name: 'Synthetic State' },
  district: { code: 'SYN', name: 'Synthetic District' },
  tehsil: { code: 'SYN', name: 'Synthetic Tehsil' },
  onboarding_status: 'published',
  is_active: true,
  has_published_map: true,
};

function lookupResponse(overrides: Partial<LookupResponse> = {}): LookupResponse {
  return {
    status: 'match',
    message: 'Plot identified.',
    gps: { lat: 0.0085, lng: 81.0005, accuracy_m: 4, accuracy_class: 'high' },
    village: village as LookupResponse['village'],
    village_candidates: [],
    plot: { plot_id: 'p1', khasra_number: 'SYN-1', village_id: village.village_id, area_sq_m: 14400 },
    candidates: [{ plot_id: 'p1', khasra_number: 'SYN-1', village_id: village.village_id, contains_point: true, distance_m: 0 }],
    map_version: { map_version_id: 'v1', version_number: 1, published_at: null },
    map_accuracy: { georeference_rmse_m: 0.4, checkpoint_rmse_m: 0.6, plots_human_verified: true, official_record_verified: false },
    disclaimer: 'Informational only.',
    ...overrides,
  };
}

function mockGeolocation(
  impl: (ok: PositionCallback, fail: PositionErrorCallback, options?: PositionOptions) => void,
) {
  const getCurrentPosition = vi.fn(impl);
  Object.defineProperty(navigator, 'geolocation', { configurable: true, value: { getCurrentPosition } });
  return getCurrentPosition;
}

function grantedAt(lat: number, lng: number, accuracy: number) {
  return mockGeolocation((ok) => {
    ok({ coords: { latitude: lat, longitude: lng, accuracy }, timestamp: Date.now() } as GeolocationPosition);
  });
}

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

afterEach(() => {
  Reflect.deleteProperty(navigator, 'geolocation');
  Reflect.deleteProperty(window, 'isSecureContext');
});

describe('LocatePage', () => {
  it('requests a high-accuracy fix, looks it up and shows the Khasra', async () => {
    const geo = grantedAt(0.0085, 81.0005, 4);
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(jsonResponse(lookupResponse()));
    renderRoute('/locate');

    await userEvent.click(screen.getByRole('button', { name: 'Use my location' }));

    expect(await screen.findByTestId('khasra-number')).toHaveTextContent('SYN-1');
    expect(geo.mock.calls[0]?.[2]).toMatchObject({ enableHighAccuracy: true, maximumAge: 0 });
    expect(fetchSpy).toHaveBeenCalledWith('/api/v1/khasra/lookup?lat=0.0085&lng=81.0005&accuracy=4', expect.any(Object));
    expect(screen.getByTestId('village-name')).toHaveTextContent('Synthetic Demo Village');
    expect(screen.getByText('Synthetic Tehsil')).toBeInTheDocument();
    expect(screen.getByTestId('accuracy-badge')).toHaveTextContent('±4 m · High GPS precision');
    expect(screen.getByRole('link', { name: 'View on map' })).toHaveAttribute(
      'href',
      '/villages/SYNTHETIC-DEMO-VILLAGE/map?lat=0.0085000&lng=81.0005000&acc=4.0&plot=p1',
    );
  });

  it('never shows a single Khasra when several plots are possible', async () => {
    grantedAt(0.0085, 81.0005, 15);
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      jsonResponse(
        lookupResponse({
          status: 'multiple_candidates',
          message: 'The location is on a shared plot boundary. Choose the correct plot.',
          plot: null,
          gps: { lat: 0.0085, lng: 81.0005, accuracy_m: 15, accuracy_class: 'caution' },
          candidates: [
            { plot_id: 'p1', khasra_number: 'SYN-1', village_id: village.village_id, contains_point: true, distance_m: 0 },
            { plot_id: 'p2', khasra_number: 'SYN-2', village_id: village.village_id, contains_point: false, distance_m: 9.5 },
          ],
        }),
      ),
    );
    renderRoute('/locate');

    await userEvent.click(screen.getByRole('button', { name: 'Use my location' }));

    expect(await screen.findByText('More than one plot is possible')).toBeInTheDocument();
    expect(screen.queryByTestId('khasra-number')).not.toBeInTheDocument();
    expect(screen.getByText('(9.5 m away)')).toBeInTheDocument();
    expect(screen.getAllByRole('link', { name: 'View' })).toHaveLength(2);
  });

  it('explains how to allow location when permission is denied', async () => {
    mockGeolocation((_ok, fail) => {
      fail({ code: 1, PERMISSION_DENIED: 1, TIMEOUT: 3, message: 'denied' } as GeolocationPositionError);
    });
    const fetchSpy = vi.spyOn(globalThis, 'fetch');
    renderRoute('/locate');

    await userEvent.click(screen.getByRole('button', { name: 'Use my location' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Location permission was denied');
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('explains that location needs HTTPS on insecure pages', async () => {
    Object.defineProperty(window, 'isSecureContext', { configurable: true, value: false });
    grantedAt(0.0085, 81.0005, 4);
    renderRoute('/locate');
    await userEvent.click(screen.getByRole('button', { name: 'Use my location' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('secure (HTTPS) connection');
  });

  it('handles browsers without geolocation', async () => {
    renderRoute('/locate');
    await userEvent.click(screen.getByRole('button', { name: 'Use my location' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('cannot share its location');
  });

  it('reports a lost connection', async () => {
    grantedAt(0.0085, 81.0005, 4);
    vi.spyOn(globalThis, 'fetch').mockRejectedValue(new TypeError('Failed to fetch'));
    renderRoute('/locate');
    await userEvent.click(screen.getByRole('button', { name: 'Use my location' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('No connection');
  });
});

describe('VillageMapPage', () => {
  const plots = {
    type: 'FeatureCollection',
    map_version_id: 'v1',
    version_number: 1,
    features: [
      {
        type: 'Feature',
        id: 'p1',
        geometry: { type: 'Polygon', coordinates: [[[81, 0.008], [81.001, 0.008], [81.001, 0.009], [81, 0.008]]] },
        properties: { plot_id: 'p1', khasra_number: 'SYN-1', area_sq_m: 14400, label_point: [81.0005, 0.0085] },
      },
    ],
  };
  const villageMap = {
    village_id: village.village_id,
    map_version: { map_version_id: 'v1', version_number: 1, published_at: null },
    bbox: [81, 0.008, 81.001, 0.009],
    plots_url: '/api/v1/villages/SYNTHETIC-DEMO-VILLAGE/plots',
    image: null,
    source_crs: 'EPSG:32644',
    map_accuracy: { georeference_rmse_m: 0.4, checkpoint_rmse_m: 0.6, plots_human_verified: true, official_record_verified: false },
    attribution: 'test',
  };
  const detail = (id: string, number: string) => ({
    plot_id: id,
    khasra_number: number,
    village,
    area_sq_m: 14400,
    geometry: plots.features[0]?.geometry,
    label_point: [81.0005, 0.0085],
    neighbours: id === 'p1' ? [{ plot_id: 'p2', khasra_number: 'SYN-2' }] : [],
    map_version: villageMap.map_version,
    map_accuracy: villageMap.map_accuracy,
    disclaimer: 'x',
  });

  function route(url: string): Response {
    if (url.endsWith('/villages/SYNTHETIC-DEMO-VILLAGE')) return jsonResponse({ ...village, aliases: [], lgd_code: null });
    if (url.endsWith('/map')) return jsonResponse(villageMap);
    if (url.endsWith('/plots')) return jsonResponse(plots);
    if (url.includes('/khasra/search')) {
      return jsonResponse({ village_id: village.village_id, query: 'SYN-1', items: [{ plot_id: 'p1', khasra_number: 'SYN-1', match: 'exact' }] });
    }
    if (url.endsWith('/khasra/p1')) return jsonResponse(detail('p1', 'SYN-1'));
    if (url.endsWith('/khasra/p2')) return jsonResponse(detail('p2', 'SYN-2'));
    return jsonResponse({ error: { code: 'not_found', message: 'nf', details: null, request_id: null } }, 404);
  }

  it('shows village details, searches a Khasra number and navigates to neighbours', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation((input) => Promise.resolve(route(input as string)));
    renderRoute('/villages/SYNTHETIC-DEMO-VILLAGE/map');

    expect(await screen.findByRole('heading', { name: 'Synthetic Demo Village' })).toBeInTheDocument();
    expect(await screen.findByTestId('map')).toBeInTheDocument();
    expect(screen.getByText(/Map version v1/)).toBeInTheDocument();

    await userEvent.type(screen.getByRole('searchbox', { name: 'Search Khasra number' }), 'SYN-1');
    await userEvent.click(screen.getByRole('button', { name: 'Find' }));
    expect(await screen.findByTestId('selected-khasra')).toHaveTextContent('SYN-1');

    await userEvent.click(screen.getByRole('button', { name: 'SYN-2' }));
    await waitFor(() => {
      expect(screen.getByTestId('selected-khasra')).toHaveTextContent('SYN-2');
    });
  });

  it('explains when a village has no published map', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() =>
      Promise.resolve(jsonResponse({ error: { code: 'not_found', message: 'no published map', details: null, request_id: null } }, 404)),
    );
    renderRoute('/villages/UP-XXX-YYY-ZZZ/map');
    expect(await screen.findByRole('heading', { name: 'Map not available' })).toBeInTheDocument();
  });
});
