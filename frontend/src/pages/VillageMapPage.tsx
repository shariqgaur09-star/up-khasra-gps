import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState, type SyntheticEvent } from 'react';
import { Link, useParams, useSearchParams } from 'react-router';

import { apiGet } from '../api/client';
import { searchKhasra, usePlotDetail, useVillageMap, useVillagePlots } from '../api/lookup';
import type { VillageDetail } from '../api/villages';
import { MapView, type LayerVisibility, type UserLocation } from '../components/MapView';
import { downloadVillage, getSaved, removeSaved } from '../lib/offline';

function parseUser(params: URLSearchParams): UserLocation | null {
  const lat = Number(params.get('lat'));
  const lng = Number(params.get('lng'));
  const accuracy = Number(params.get('acc'));
  if (!params.has('lat') || !Number.isFinite(lat) || !Number.isFinite(lng) || !(accuracy > 0)) return null;
  if (Math.abs(lat) > 90 || Math.abs(lng) > 180) return null;
  return { lat, lng, accuracy };
}

const LAYER_LABELS: Record<keyof LayerVisibility, string> = {
  basemap: 'Basemap (OpenStreetMap)',
  cadastral: 'Cadastral map image',
  plots: 'Khasra plot outlines',
  labels: 'Khasra numbers (zoom in)',
};

export function VillageMapPage() {
  const { villageId = '' } = useParams();
  const [params, setParams] = useSearchParams();
  const selectedPlotId = params.get('plot');
  const user = parseUser(params);
  const [layers, setLayers] = useState<LayerVisibility>({ basemap: true, cadastral: true, plots: true, labels: true });
  const [query, setQuery] = useState('');

  const village = useQuery({
    queryKey: ['village', villageId],
    queryFn: ({ signal }) => apiGet<VillageDetail>(`/villages/${encodeURIComponent(villageId)}`, { signal }),
  });
  const villageMap = useVillageMap(villageId);
  const plots = useVillagePlots(villageId, villageMap.isSuccess);
  const plot = usePlotDetail(selectedPlotId);
  const search = useMutation({ mutationFn: (number: string) => searchKhasra(villageId, number) });
  const queryClient = useQueryClient();
  const saved = useQuery({
    queryKey: ['offline', villageId],
    queryFn: async () => (await getSaved(villageId)) ?? null,
  });
  const saveOffline = useMutation({
    mutationFn: () => downloadVillage(villageId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['offline', villageId] }),
  });
  const forget = useMutation({
    mutationFn: () => removeSaved(villageId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['offline', villageId] }),
  });

  // Online data first; the copy saved on this device when the server is unreachable.
  const offlineCopy = saved.data ?? null;
  const mapData = villageMap.data ?? offlineCopy?.map;
  const plotsData = plots.data ?? (villageMap.isError ? offlineCopy?.plots : undefined);
  const villageData = village.data ?? offlineCopy?.village;
  const usingOffline = !villageMap.data && Boolean(offlineCopy) && villageMap.isError;

  function select(plotId: string) {
    const next = new URLSearchParams(params);
    next.set('plot', plotId);
    setParams(next, { replace: true });
  }

  function onSearch(e: SyntheticEvent<HTMLFormElement>) {
    e.preventDefault();
    const q = query.trim();
    if (!q) return;
    search.mutate(q, {
      onSuccess: (data) => {
        const exact = data.items.find((i) => i.match === 'exact');
        if (exact) select(exact.plot_id);
      },
    });
  }

  if ((villageMap.isError || village.isError) && !offlineCopy && !saved.isPending) {
    return (
      <div className="space-y-2 py-6">
        <h1 className="text-xl font-bold">Map not available</h1>
        <p role="alert">This village has no published cadastral map yet, or it could not be loaded.</p>
        <Link to="/villages" className="text-green-800 underline">
          See village coverage
        </Link>
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <div>
        <h1 className="text-xl font-bold">{villageData?.name ?? villageId}</h1>
        {villageData ? (
          <p className="text-sm text-slate-600">
            {villageData.tehsil.name} · {villageData.district.name} · {villageData.state.name}
            {mapData ? ` · Map version v${String(mapData.map_version.version_number)}` : ''}
          </p>
        ) : null}
        {usingOffline && offlineCopy ? (
          <p role="status" className="mt-1 rounded bg-amber-100 p-2 text-sm text-amber-900">
            Offline — showing the copy saved on this device (version v{offlineCopy.map.map_version.version_number},
            last synchronised {new Date(offlineCopy.saved_at).toLocaleString()}).
          </p>
        ) : null}
      </div>

      <div className="h-[55vh] overflow-hidden rounded-lg border border-slate-300 md:h-[65vh]">
        {mapData && plotsData ? (
          <MapView
            villageMap={mapData}
            plots={plotsData}
            selectedPlotId={selectedPlotId}
            onSelectPlot={select}
            user={user}
            layers={layers}
          />
        ) : (
          <p aria-busy="true" className="p-4 text-sm text-slate-600">
            Loading map…
          </p>
        )}
      </div>

      <form role="search" onSubmit={onSearch} className="flex gap-2">
        <label htmlFor="khasra-search" className="sr-only">
          Search Khasra number
        </label>
        <input
          id="khasra-search"
          type="search"
          value={query}
          maxLength={64}
          onChange={(e) => {
            setQuery(e.target.value);
          }}
          placeholder="Khasra number, e.g. 123/1"
          className="min-w-0 flex-1 rounded-md border border-slate-300 px-3 py-2"
        />
        <button type="submit" className="rounded-md bg-green-800 px-4 py-2 text-white">
          Find
        </button>
      </form>
      {search.data && search.data.items.length === 0 ? <p className="text-sm">No plot with that number.</p> : null}
      {search.data && search.data.items.length > 0 && !search.data.items.some((i) => i.match === 'exact') ? (
        <ul aria-label="Search results" className="flex flex-wrap gap-2 text-sm">
          {search.data.items.map((i) => (
            <li key={i.plot_id}>
              <button
                type="button"
                onClick={() => {
                  select(i.plot_id);
                }}
                className="rounded border border-slate-300 px-2 py-1"
              >
                {i.khasra_number}
              </button>
            </li>
          ))}
        </ul>
      ) : null}

      {plot.data ? (
        <section aria-label="Selected plot" className="rounded-lg border border-yellow-400 bg-yellow-50 p-3 text-sm">
          <p className="text-lg font-semibold">
            Khasra <span data-testid="selected-khasra">{plot.data.khasra_number}</span>
          </p>
          <p>
            Mapped area: {plot.data.area_sq_m != null ? `${Math.round(plot.data.area_sq_m).toLocaleString('en-IN')} m²` : '—'}
          </p>
          {plot.data.neighbours.length > 0 ? (
            <p className="mt-1">
              Neighbouring plots:{' '}
              {plot.data.neighbours.map((n, i) => (
                <span key={n.plot_id}>
                  {i > 0 ? ', ' : ''}
                  <button
                    type="button"
                    className="text-green-800 underline"
                    onClick={() => {
                      select(n.plot_id);
                    }}
                  >
                    {n.khasra_number}
                  </button>
                </span>
              ))}
            </p>
          ) : null}
        </section>
      ) : null}

      <section aria-label="Offline use" className="flex flex-wrap items-center gap-2 text-sm">
        {offlineCopy ? (
          <>
            <span data-testid="offline-status">
              Saved for offline use: v{offlineCopy.map.map_version.version_number}, synchronised{' '}
              {new Date(offlineCopy.saved_at).toLocaleString()}
            </span>
            <button type="button" disabled={saveOffline.isPending} onClick={() => { saveOffline.mutate(); }} className="rounded border px-2 py-1">
              Update now
            </button>
            <button type="button" onClick={() => { forget.mutate(); }} className="rounded border px-2 py-1">
              Remove from device
            </button>
          </>
        ) : (
          <button
            type="button"
            disabled={saveOffline.isPending || !villageMap.data}
            onClick={() => { saveOffline.mutate(); }}
            className="rounded border border-green-800 px-3 py-1 text-green-900"
          >
            {saveOffline.isPending ? 'Saving…' : 'Save for offline use'}
          </button>
        )}
        {saveOffline.isError ? <span role="alert" className="text-red-700">Could not save this map.</span> : null}
      </section>

      <details className="rounded-lg border border-slate-200 bg-white p-3 text-sm">
        <summary className="cursor-pointer font-medium">Layers and legend</summary>
        <fieldset className="mt-2 space-y-1">
          <legend className="sr-only">Map layers</legend>
          {(Object.keys(LAYER_LABELS) as (keyof LayerVisibility)[]).map((key) => (
            <label key={key} className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={layers[key]}
                onChange={(e) => {
                  setLayers({ ...layers, [key]: e.target.checked });
                }}
              />
              {LAYER_LABELS[key]}
            </label>
          ))}
        </fieldset>
        <ul className="mt-3 space-y-1" aria-label="Legend">
          <li><span className="mr-2 inline-block h-3 w-5 border border-green-900 bg-green-500/20 align-middle" />Khasra plot</li>
          <li><span className="mr-2 inline-block h-3 w-5 border-2 border-yellow-700 bg-yellow-300/60 align-middle" />Selected plot</li>
          <li><span className="mr-2 inline-block h-3 w-3 rounded-full bg-blue-700 align-middle" />Your GPS position (circle = GPS accuracy)</li>
        </ul>
        {mapData ? (
          <p className="mt-3 text-xs text-slate-600">
            Accuracy notes: GPS accuracy is reported by your device. Map georeferencing check-point error:{' '}
            {mapData.map_accuracy.checkpoint_rmse_m != null
              ? `${mapData.map_accuracy.checkpoint_rmse_m.toFixed(1)} m`
              : 'not reported'}
            . Plots were digitized and verified by reviewers. This is not an official record verification.
          </p>
        ) : null}
      </details>
    </div>
  );
}
