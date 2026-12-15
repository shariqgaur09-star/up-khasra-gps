import { Link } from 'react-router';

import type { OfflineResult } from '../lib/offline';

const TITLES: Record<OfflineResult['status'], string> = {
  match: 'Khasra identified (offline estimate)',
  multiple_candidates: 'More than one plot is possible',
  improve_accuracy: 'GPS fix not precise enough',
  accuracy_too_low: 'GPS fix too imprecise',
  not_found: 'Not inside a plot of any map saved on this device',
};

export function OfflineResultCard({
  result,
  gps,
}: {
  result: OfflineResult;
  gps: { lat: number; lng: number; accuracy: number };
}) {
  const saved = result.saved;
  const only = result.status === 'match' ? result.candidates[0] : undefined;
  return (
    <section aria-label="Offline lookup result" className="space-y-3 rounded-lg border border-amber-400 bg-amber-50 p-4">
      <p role="status" className="text-sm font-semibold text-amber-900">
        Offline — result from a map saved on this device, not checked with the server.
      </p>
      <p className="text-sm text-slate-700">{TITLES[result.status]}</p>
      {only ? (
        <p className="text-3xl font-bold text-green-900">
          Khasra <span data-testid="khasra-number">{only.khasra_number}</span>
        </p>
      ) : null}
      {saved ? (
        <p className="text-sm">
          {saved.village.name} · {saved.village.tehsil.name} · {saved.village.district.name} · map version v
          {saved.map.map_version.version_number} · saved{' '}
          <span data-testid="offline-saved-at">{new Date(saved.saved_at).toLocaleString()}</span>
        </p>
      ) : null}
      {result.status !== 'match' && result.candidates.length > 0 ? (
        <ul className="text-sm">
          {result.candidates.map((c) => (
            <li key={c.plot_id}>
              Khasra <strong>{c.khasra_number}</strong>{' '}
              {c.contains_point ? '(contains your position)' : `(${c.distance_m.toFixed(1)} m away)`}
            </li>
          ))}
        </ul>
      ) : null}
      <p className="text-xs text-slate-600">
        Your position: {gps.lat.toFixed(6)}, {gps.lng.toFixed(6)} (±{gps.accuracy.toFixed(0)} m)
      </p>
      {saved ? (
        <Link
          to={`/villages/${encodeURIComponent(saved.village_id)}/map?lat=${gps.lat.toFixed(7)}&lng=${gps.lng.toFixed(7)}&acc=${gps.accuracy.toFixed(1)}${only ? `&plot=${only.plot_id}` : ''}`}
          className="inline-block rounded-md bg-green-800 px-4 py-2 text-white"
        >
          View saved map
        </Link>
      ) : null}
    </section>
  );
}
