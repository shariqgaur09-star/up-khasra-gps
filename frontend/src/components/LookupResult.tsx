import { Link } from 'react-router';

import { ACCURACY_LABELS, type LookupResponse } from '../api/lookup';
import { mapLink } from '../lib/links';

const STATUS_TITLES: Record<LookupResponse['status'], string> = {
  match: 'Khasra identified',
  multiple_candidates: 'More than one plot is possible',
  no_plot: 'Not inside a mapped plot',
  improve_accuracy: 'GPS fix not precise enough',
  accuracy_too_low: 'GPS fix too imprecise',
  ambiguous_village: 'Village boundary is ambiguous here',
  outside_coverage: 'Location not covered yet',
};

const ACCURACY_COLORS = {
  high: 'bg-green-100 text-green-800',
  normal: 'bg-green-100 text-green-800',
  caution: 'bg-amber-100 text-amber-800',
  improve: 'bg-orange-100 text-orange-800',
  unreliable: 'bg-red-100 text-red-800',
} as const;


export function AccuracyBadge({ result }: { result: LookupResponse }) {
  const { accuracy_class: klass, accuracy_m } = result.gps;
  return (
    <span
      data-testid="accuracy-badge"
      className={`inline-block rounded-full px-2 py-0.5 text-xs font-medium ${ACCURACY_COLORS[klass]}`}
    >
      ±{accuracy_m.toFixed(0)} m · {ACCURACY_LABELS[klass]}
    </span>
  );
}

export function LookupResult({ result }: { result: LookupResponse }) {
  const { village, plot, candidates, gps, map_version: version, map_accuracy: mapAcc } = result;
  return (
    <section aria-label="Lookup result" className="space-y-4 rounded-lg border border-slate-300 bg-white p-4">
      <div>
        <p className="text-sm text-slate-600">{STATUS_TITLES[result.status]}</p>
        {plot ? (
          <p className="mt-1 text-3xl font-bold text-green-900">
            Khasra <span data-testid="khasra-number">{plot.khasra_number}</span>
          </p>
        ) : null}
        <p role="status" className="mt-1 text-slate-800">
          {result.message}
        </p>
      </div>

      {village ? (
        <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
          <dt className="text-slate-500">Village</dt>
          <dd data-testid="village-name">{village.name}</dd>
          <dt className="text-slate-500">Tehsil</dt>
          <dd>{village.tehsil.name}</dd>
          <dt className="text-slate-500">District</dt>
          <dd>{village.district.name}</dd>
          {plot?.area_sq_m != null ? (
            <>
              <dt className="text-slate-500">Plot area</dt>
              <dd>{Math.round(plot.area_sq_m).toLocaleString('en-IN')} m² (mapped)</dd>
            </>
          ) : null}
          {version ? (
            <>
              <dt className="text-slate-500">Map version</dt>
              <dd>v{version.version_number}</dd>
            </>
          ) : null}
        </dl>
      ) : null}

      {candidates.length > 0 && result.status !== 'match' ? (
        <div>
          <h3 className="text-sm font-semibold">Possible plots</h3>
          <ul className="mt-1 divide-y divide-slate-200 rounded border border-slate-200">
            {candidates.map((c) => (
              <li key={c.plot_id} className="flex items-center justify-between p-2 text-sm">
                <span>
                  Khasra <strong>{c.khasra_number}</strong>{' '}
                  <span className="text-slate-500">
                    {c.contains_point ? '(contains your position)' : `(${c.distance_m.toFixed(1)} m away)`}
                  </span>
                </span>
                {village ? (
                  <Link to={mapLink(c.village_id, result, c.plot_id)} className="text-green-800 underline">
                    View
                  </Link>
                ) : null}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      <div className="space-y-1 text-xs text-slate-600">
        <p>
          Your position: {gps.lat.toFixed(6)}, {gps.lng.toFixed(6)} <AccuracyBadge result={result} />
        </p>
        {mapAcc ? (
          <p>
            Map georeferencing check-point error:{' '}
            {mapAcc.checkpoint_rmse_m != null ? `${mapAcc.checkpoint_rmse_m.toFixed(1)} m` : 'not reported'} ·
            plots verified by a reviewer · not an official record verification.
          </p>
        ) : null}
      </div>

      {village ? (
        <Link
          to={mapLink(village.village_id, result, plot?.plot_id)}
          className="inline-block rounded-md bg-green-800 px-4 py-2 text-white"
        >
          View on map
        </Link>
      ) : null}
    </section>
  );
}
