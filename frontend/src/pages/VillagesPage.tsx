import { useState, type SyntheticEvent } from 'react';

import { STATUS_LABELS, useVillages, type VillageSummary } from '../api/villages';

const PAGE_SIZE = 25;

function StatusBadge({ village }: { village: VillageSummary }) {
  const available = village.has_published_map;
  return (
    <span
      className={`inline-block shrink-0 whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ${
        available ? 'bg-green-100 text-green-800' : 'bg-slate-100 text-slate-700'
      }`}
    >
      {available ? 'Available' : STATUS_LABELS[village.onboarding_status]}
    </span>
  );
}

export function VillagesPage() {
  const [offset, setOffset] = useState(0);
  const [search, setSearch] = useState('');
  const [query, setQuery] = useState('');
  const { data, isPending, isError } = useVillages({
    limit: PAGE_SIZE,
    offset,
    ...(query ? { q: query } : {}),
  });

  function onSubmit(e: SyntheticEvent<HTMLFormElement>) {
    e.preventDefault();
    setOffset(0);
    setQuery(search.trim());
  }

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-2xl font-bold">Village coverage</h1>
        <p className="mt-1 text-sm text-slate-600">
          GPS lookup works only in villages marked “Available”. Other villages are still being
          onboarded from their official cadastral maps.
        </p>
      </div>

      <form role="search" onSubmit={onSubmit} className="flex gap-2">
        <label htmlFor="village-search" className="sr-only">
          Search villages
        </label>
        <input
          id="village-search"
          type="search"
          value={search}
          maxLength={64}
          onChange={(e) => {
            setSearch(e.target.value);
          }}
          placeholder="Village name or code"
          className="min-w-0 flex-1 rounded-md border border-slate-300 px-3 py-2"
        />
        <button type="submit" className="rounded-md bg-green-800 px-4 py-2 text-white">
          Search
        </button>
      </form>

      {isPending && <p aria-busy="true">Loading villages…</p>}
      {isError && (
        <p role="alert" className="text-red-700">
          Could not load villages. Please try again.
        </p>
      )}
      {data && (
        <>
          {data.items.length === 0 ? (
            <p>No villages found.</p>
          ) : (
            <ul className="divide-y divide-slate-200 rounded-lg border border-slate-200 bg-white">
              {data.items.map((v) => (
                <li key={v.village_id} className="flex items-start justify-between gap-3 p-3">
                  <div>
                    <p className="font-medium">{v.name}</p>
                    <p className="text-xs text-slate-600">
                      {v.tehsil.name} · {v.district.name} · {v.state.name}
                    </p>
                    <p className="font-mono text-xs text-slate-500">{v.village_id}</p>
                  </div>
                  <StatusBadge village={v} />
                </li>
              ))}
            </ul>
          )}
          <nav aria-label="Pagination" className="flex items-center justify-between text-sm">
            <button
              type="button"
              disabled={offset === 0}
              onClick={() => {
                setOffset(Math.max(0, offset - PAGE_SIZE));
              }}
              className="rounded-md border px-3 py-1 disabled:opacity-40"
            >
              Previous
            </button>
            <span>
              {data.total === 0
                ? '0 villages'
                : `${String(offset + 1)}–${String(offset + data.items.length)} of ${String(data.total)}`}
            </span>
            <button
              type="button"
              disabled={offset + PAGE_SIZE >= data.total}
              onClick={() => {
                setOffset(offset + PAGE_SIZE);
              }}
              className="rounded-md border px-3 py-1 disabled:opacity-40"
            >
              Next
            </button>
          </nav>
        </>
      )}
    </div>
  );
}
