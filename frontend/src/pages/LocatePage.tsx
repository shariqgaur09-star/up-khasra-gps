import { useMutation } from '@tanstack/react-query';
import { useState } from 'react';

import { ApiError } from '../api/client';
import { lookupKhasra, type LookupResponse } from '../api/lookup';
import { LookupResult } from '../components/LookupResult';
import { OfflineResultCard } from '../components/OfflineResult';
import { parseLatLng } from '../lib/coords';
import { GeolocationError, getCurrentPosition } from '../lib/geolocation';
import { listSaved, offlineLookup, type OfflineResult } from '../lib/offline';

type Outcome =
  | { kind: 'online'; result: LookupResponse }
  | { kind: 'offline'; result: OfflineResult; gps: { lat: number; lng: number; accuracy: number } };

async function locateOnlineOrOffline(lat: number, lng: number, accuracy: number): Promise<Outcome> {
  try {
    return { kind: 'online', result: await lookupKhasra(lat, lng, accuracy) };
  } catch (err) {
    // Only a lost connection falls back to saved maps; server errors are shown as such.
    if (!(err instanceof ApiError && err.code === 'network_error')) throw err;
    const saved = await listSaved().catch(() => []);
    if (saved.length === 0) throw err;
    return { kind: 'offline', result: offlineLookup(lat, lng, accuracy, saved), gps: { lat, lng, accuracy } };
  }
}

const PERMISSION_HELP: Record<GeolocationError['reason'], string> = {
  insecure:
    'Location can only be used over a secure (HTTPS) connection. Open this site using its https:// address.',
  denied:
    'Location permission was denied. Allow location for this site in your browser settings, then try again.',
  unsupported: 'This device or browser cannot share its location.',
  unavailable: 'Your location could not be determined. Move to open sky and try again.',
  timeout: 'Getting your location took too long. Move to open sky and try again.',
};

export function LocatePage() {
  const [locating, setLocating] = useState(false);
  const [geoError, setGeoError] = useState<GeolocationError | null>(null);
  const [typed, setTyped] = useState('');
  const [typedAccuracy, setTypedAccuracy] = useState('5');
  const [typedError, setTypedError] = useState<string | null>(null);
  const lookup = useMutation({
    mutationFn: ({ lat, lng, accuracy }: { lat: number; lng: number; accuracy: number }) =>
      locateOnlineOrOffline(lat, lng, accuracy),
  });

  async function locate() {
    setGeoError(null);
    lookup.reset();
    setLocating(true);
    try {
      const pos = await getCurrentPosition();
      lookup.mutate({ lat: pos.lat, lng: pos.lng, accuracy: Math.max(pos.accuracy, 0.1) });
    } catch (err) {
      setGeoError(
        err instanceof GeolocationError ? err : new GeolocationError('unavailable', 'Unknown location error'),
      );
    } finally {
      setLocating(false);
    }
  }

  function lookupTyped(e: React.SyntheticEvent<HTMLFormElement>) {
    e.preventDefault();
    setGeoError(null);
    const point = parseLatLng(typed);
    const accuracy = Number(typedAccuracy);
    if (!point) {
      setTypedError('Enter latitude and longitude, e.g. 29.6494, 77.7446');
      return;
    }
    if (!Number.isFinite(accuracy) || accuracy <= 0 || accuracy > 1000) {
      setTypedError('Accuracy must be between 0.1 and 1000 metres');
      return;
    }
    setTypedError(null);
    lookup.reset();
    lookup.mutate({ ...point, accuracy: Math.max(accuracy, 0.1) });
  }

  const busy = locating || lookup.isPending;
  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-2xl font-bold">Find the Khasra at my location</h1>
        <p className="mt-1 text-sm text-slate-600">
          Your phone&apos;s GPS position is sent to the server once to look up the plot. It is not stored with
          your identity.
        </p>
      </div>

      <button
        type="button"
        onClick={() => void locate()}
        disabled={busy}
        className="w-full rounded-md bg-green-800 px-4 py-3 text-lg font-semibold text-white disabled:opacity-60"
      >
        {locating ? 'Getting your location…' : lookup.isPending ? 'Looking up…' : lookup.data ? 'Locate again' : 'Use my location'}
      </button>

      <form onSubmit={lookupTyped} aria-label="Enter coordinates" className="space-y-2 rounded-md border p-3">
        <p className="font-medium">Or enter GPS coordinates</p>
        <div className="flex flex-wrap items-end gap-2">
          <label className="flex-1 text-sm">
            Latitude, longitude
            <input
              value={typed}
              onChange={(e) => { setTyped(e.target.value); }}
              placeholder="29.6494, 77.7446"
              inputMode="decimal"
              className="mt-1 block w-full rounded border px-2 py-2 font-mono"
            />
          </label>
          <label className="text-sm">
            Accuracy (m)
            <input
              value={typedAccuracy}
              onChange={(e) => { setTypedAccuracy(e.target.value); }}
              type="number"
              min={0.1}
              max={1000}
              step="any"
              className="mt-1 block w-20 rounded border px-2 py-2"
            />
          </label>
          <button type="submit" disabled={busy} className="rounded-md bg-slate-700 px-4 py-2 font-semibold text-white disabled:opacity-60">
            Look up
          </button>
        </div>
        {typedError ? <p role="alert" className="text-sm text-red-700">{typedError}</p> : null}
        <p className="text-xs text-slate-500">Copy coordinates from Google Maps (long-press a spot) or a GPS app.</p>
      </form>

      {geoError ? (
        <p role="alert" className="rounded-md border border-red-300 bg-red-50 p-3 text-red-800">
          {PERMISSION_HELP[geoError.reason]}
        </p>
      ) : null}
      {lookup.isError ? (
        <p role="alert" className="rounded-md border border-red-300 bg-red-50 p-3 text-red-800">
          {lookup.error instanceof ApiError && lookup.error.code === 'network_error'
            ? 'No connection to the server, and no village map is saved on this device for offline use.'
            : 'The lookup failed. Please try again.'}
        </p>
      ) : null}
      {lookup.data?.kind === 'online' ? <LookupResult result={lookup.data.result} /> : null}
      {lookup.data?.kind === 'offline' ? <OfflineResultCard result={lookup.data.result} gps={lookup.data.gps} /> : null}
    </div>
  );
}
