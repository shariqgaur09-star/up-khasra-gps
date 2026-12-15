import { Link } from 'react-router';

import { SystemStatus } from '../components/SystemStatus';

const STEPS = [
  'Allow location access on your phone.',
  'The village containing your position is identified from published village boundaries.',
  'The Khasra plot containing your position is highlighted on the village cadastral map.',
  'You can also select a plot on the map or search by Khasra number.',
];

export function HomePage() {
  return (
    <div className="space-y-6">
      <section>
        <h1 className="text-2xl font-bold text-slate-900">Find your Khasra number by GPS</h1>
        <p className="mt-2 text-slate-700">
          Identify the cadastral plot (Khasra) at your current location in Uttar Pradesh — no
          need to know the village name or plot number.
        </p>
      </section>

      <section aria-labelledby="how-it-works">
        <h2 id="how-it-works" className="text-lg font-semibold">
          How it works
        </h2>
        <ol className="mt-2 list-decimal space-y-1 pl-5 text-slate-700">
          {STEPS.map((step) => (
            <li key={step}>{step}</li>
          ))}
        </ol>
      </section>

      <Link
        to="/locate"
        className="block w-full rounded-md bg-green-800 px-4 py-3 text-center text-lg font-semibold text-white"
      >
        Find my Khasra
      </Link>

      <section
        aria-label="Availability"
        className="rounded-lg border border-slate-300 bg-white p-4 text-sm text-slate-700"
      >
        <p className="font-medium">Works only in villages with a published map.</p>
        <p className="mt-1">
          Villages become searchable after an administrator has uploaded, georeferenced, digitized,
          validated and published their official cadastral map.
        </p>
        <Link to="/villages" className="mt-2 inline-block text-green-800 underline">
          See village coverage
        </Link>
      </section>

      <SystemStatus />
    </div>
  );
}
