import { useHealth } from '../api/health';

const CHECK_LABELS: Record<string, string> = {
  database: 'Database',
  postgis: 'Spatial engine (PostGIS)',
  redis: 'Job queue (Redis)',
  storage: 'File storage',
};

export function SystemStatus() {
  const { data, isPending, isError } = useHealth();

  if (isPending) {
    return (
      <section aria-label="System status" aria-busy="true" className="text-sm text-slate-500">
        Checking system status…
      </section>
    );
  }

  if (isError) {
    return (
      <section aria-label="System status" className="rounded-lg border border-red-300 bg-red-50 p-4">
        <p role="status" className="font-medium text-red-800">
          Server unreachable
        </p>
        <p className="mt-1 text-sm text-red-700">
          The application server could not be contacted. Check your connection and try again.
        </p>
      </section>
    );
  }

  const healthy = data.status === 'ok';
  return (
    <section
      aria-label="System status"
      className={`rounded-lg border p-4 ${
        healthy ? 'border-green-300 bg-green-50' : 'border-amber-300 bg-amber-50'
      }`}
    >
      <p role="status" className={`font-medium ${healthy ? 'text-green-800' : 'text-amber-800'}`}>
        {healthy ? 'All systems operational' : 'Service degraded'}
      </p>
      <ul className="mt-2 space-y-1 text-sm">
        {Object.entries(data.checks).map(([name, check]) => (
          <li key={name} className="flex items-center justify-between gap-4">
            <span>{CHECK_LABELS[name] ?? name}</span>
            <span
              data-testid={`check-${name}`}
              className={check.status === 'ok' ? 'text-green-700' : 'font-semibold text-red-700'}
            >
              {check.status === 'ok' ? 'OK' : 'Unavailable'}
            </span>
          </li>
        ))}
      </ul>
      <p className="mt-2 text-xs text-slate-500">API version {data.version}</p>
    </section>
  );
}
