import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Map as MapLibreMap,
  NavigationControl,
  type GeoJSONSource,
  type StyleSpecification,
} from 'maplibre-gl';
import 'maplibre-gl/dist/maplibre-gl.css';

import '../../lib/maplibre';
import { useEffect, useRef, useState } from 'react';

import { hasRole, useMapVersion, type AdminPlotFeature, type Job, type MapVersion, type MapView } from '../../api/admin';
import { apiRequest, errorMessage, getToken } from '../../api/client';
import { useCurrentUser } from '../../lib/auth';

interface Props {
  version: MapVersion;
  editable: boolean;
}

interface PlotCollection {
  type: 'FeatureCollection';
  features: AdminPlotFeature[];
}

const EMPTY: GeoJSON.FeatureCollection = { type: 'FeatureCollection', features: [] };
export const UNLABELLED_PREFIX = 'UNLABELLED-';
const RASTER = new Set(['pdf', 'jpeg', 'png', 'tiff']);

function bbox(geometry: GeoJSON.Geometry): [number, number, number, number] {
  const b: [number, number, number, number] = [Infinity, Infinity, -Infinity, -Infinity];
  const visit = (c: unknown): void => {
    if (Array.isArray(c) && typeof c[0] === 'number') {
      const [x, y] = c as [number, number];
      b[0] = Math.min(b[0], x); b[1] = Math.min(b[1], y); b[2] = Math.max(b[2], x); b[3] = Math.max(b[3], y);
    } else if (Array.isArray(c)) c.forEach(visit);
  };
  if ('coordinates' in geometry) visit(geometry.coordinates);
  return b;
}

function sketch(vertices: [number, number][]): GeoJSON.FeatureCollection {
  if (vertices.length === 0) return EMPTY;
  const features: GeoJSON.Feature[] = vertices.map((v) => ({
    type: 'Feature',
    properties: {},
    geometry: { type: 'Point', coordinates: v },
  }));
  if (vertices.length > 1) {
    features.push({ type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: [...vertices, vertices[0] as [number, number]] } });
  }
  return { type: 'FeatureCollection', features };
}

export function PlotEditor({ version, editable }: Props) {
  const queryClient = useQueryClient();
  const me = useCurrentUser();
  const canVerify = hasRole(me.data, 'reviewer', 'admin');
  const container = useRef<HTMLDivElement>(null);
  const mapRef = useRef<MapLibreMap | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [drawing, setDrawing] = useState(false);
  const drawingRef = useRef(false);
  const [vertices, setVertices] = useState<[number, number][]>([]);
  const [newNumber, setNewNumber] = useState('');
  const [selected, setSelected] = useState<string | null>(null);
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const [rename, setRename] = useState('');
  const { busy } = useMapVersion(version.id);
  const wasBusy = useRef(busy);

  const view = useQuery({
    queryKey: ['admin', 'view', version.id, version.processing_status],
    queryFn: ({ signal }) => apiRequest<MapView>(`/admin/maps/${version.id}/view`, { signal }),
  });
  const plots = useQuery({
    queryKey: ['admin', 'plots', version.id],
    queryFn: ({ signal }) => apiRequest<PlotCollection>(`/admin/maps/${version.id}/plots`, { signal }),
  });
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ['admin', 'plots', version.id] });
    void queryClient.invalidateQueries({ queryKey: ['admin', 'map', version.id] });
  };
  const createPlot = useMutation({
    mutationFn: (body: unknown) => apiRequest(`/admin/maps/${version.id}/plots`, { method: 'POST', json: body }),
    onSuccess: () => {
      setVertices([]);
      setNewNumber('');
      refresh();
    },
  });
  const updatePlot = useMutation({
    mutationFn: ({ id, number }: { id: string; number: string }) =>
      apiRequest(`/admin/plots/${id}`, { method: 'PATCH', json: { khasra_number: number } }),
    onSuccess: refresh,
  });
  const deletePlot = useMutation({
    mutationFn: (id: string) => apiRequest(`/admin/plots/${id}`, { method: 'DELETE' }),
    onSuccess: () => {
      setSelected(null);
      refresh();
    },
  });
  const verify = useMutation({
    mutationFn: (ids: string[]) =>
      apiRequest(`/admin/maps/${version.id}/plots/verify`, { method: 'POST', json: { plot_ids: ids } }),
    onSuccess: () => {
      setChecked(new Set());
      refresh();
    },
  });

  useEffect(() => {
    drawingRef.current = drawing;
  }, [drawing]);

  // Reload plots when a background job (e.g. automatic extraction) finishes.
  useEffect(() => {
    if (wasBusy.current && !busy) refresh();
    wasBusy.current = busy;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [busy]);

  // Create the map once the extent is known.
  useEffect(() => {
    const v = view.data;
    if (!container.current || !v?.bbox) return;
    const style: StyleSpecification = {
      version: 8,
      sources: {
        plots: { type: 'geojson', data: EMPTY, promoteId: 'plot_id' },
        sketch: { type: 'geojson', data: EMPTY },
      },
      layers: [{ id: 'bg', type: 'background', paint: { 'background-color': '#e2e8f0' } }],
    };
    if (v.image) {
      style.sources.image = {
        type: 'image',
        url: v.image.url,
        coordinates: v.image.coordinates as [[number, number], [number, number], [number, number], [number, number]],
      };
      style.layers.push({ id: 'image', type: 'raster', source: 'image' });
    }
    style.layers.push(
      { id: 'plots-fill', type: 'fill', source: 'plots', paint: { 'fill-color': ['match', ['get', 'validation_status'], 'verified', '#22c55e', '#f97316'], 'fill-opacity': 0.25 } },
      { id: 'plots-line', type: 'line', source: 'plots', paint: { 'line-color': '#14532d', 'line-width': 1.5 } },
      { id: 'plots-selected', type: 'line', source: 'plots', filter: ['==', ['get', 'plot_id'], ''], paint: { 'line-color': '#a16207', 'line-width': 4 } },
      { id: 'sketch-line', type: 'line', source: 'sketch', paint: { 'line-color': '#dc2626', 'line-width': 2, 'line-dasharray': [2, 1] } },
      { id: 'sketch-points', type: 'circle', source: 'sketch', filter: ['==', ['geometry-type'], 'Point'], paint: { 'circle-radius': 4, 'circle-color': '#dc2626' } },
    );
    let map: MapLibreMap;
    try {
      map = new MapLibreMap({
        container: container.current,
        style,
        bounds: v.bbox,
        fitBoundsOptions: { padding: 20 },
        maxZoom: 22,
        // The preview image is an authenticated admin resource.
        transformRequest: (url) => {
          const token = getToken();
          return url.includes('/api/v1/admin/') && token
            ? { url, headers: { Authorization: `Bearer ${token}` } }
            : { url };
        },
      });
    } catch {
      return;
    }
    map.addControl(new NavigationControl({ showCompass: false }), 'top-right');
    map.doubleClickZoom.disable();
    map.on('load', () => {
      setLoaded(true);
    });
    map.on('click', (e) => {
      if (drawingRef.current) {
        setVertices((prev) => [...prev, [e.lngLat.lng, e.lngLat.lat]]);
        return;
      }
      const hit = map.queryRenderedFeatures(e.point, { layers: ['plots-fill'] })[0];
      setSelected((hit?.properties.plot_id as string | undefined) ?? null);
      setRename((hit?.properties.khasra_number as string | undefined) ?? '');
    });
    mapRef.current = map;
    return () => {
      map.remove();
      mapRef.current = null;
      setLoaded(false);
    };
  }, [view.data]);

  useEffect(() => {
    if (!loaded || !plots.data) return;
    const data: GeoJSON.FeatureCollection = {
      type: 'FeatureCollection',
      features: plots.data.features.map((f) => ({ ...f, properties: { ...f.properties } })),
    };
    void mapRef.current?.getSource<GeoJSONSource>('plots')?.setData(data);
  }, [plots.data, loaded]);

  useEffect(() => {
    if (!loaded) return;
    void mapRef.current?.getSource<GeoJSONSource>('sketch')?.setData(sketch(vertices));
  }, [vertices, loaded]);

  useEffect(() => {
    if (!loaded) return;
    mapRef.current?.setFilter('plots-selected', ['==', ['get', 'plot_id'], selected ?? '']);
  }, [selected, loaded]);

  function finishPolygon() {
    if (vertices.length < 3 || !newNumber.trim()) return;
    const ring = [...vertices, vertices[0] as [number, number]];
    createPlot.mutate({ khasra_number: newNumber.trim(), geometry: { type: 'Polygon', coordinates: [ring] } });
    setDrawing(false);
  }

  const features = plots.data?.features ?? [];
  const selectedPlot = features.find((f) => f.id === selected);
  const unverified = features.filter((f) => f.properties.validation_status !== 'verified');
  const unlabelled = features.filter((f) => f.properties.khasra_number.startsWith(UNLABELLED_PREFIX));

  function select(f: AdminPlotFeature | undefined) {
    if (!f) return;
    setSelected(f.id);
    setRename(f.properties.khasra_number.startsWith(UNLABELLED_PREFIX) ? '' : f.properties.khasra_number);
    mapRef.current?.fitBounds(bbox(f.geometry), { padding: 120, maxZoom: 20, duration: 300 });
  }

  function nextUnlabelled() {
    const after = unlabelled.find((f) => f.id !== selected);
    select(after);
  }

  function saveRename(andNext: boolean) {
    if (!selectedPlot || !rename.trim()) return;
    const current = selectedPlot.id;
    updatePlot.mutate(
      { id: current, number: rename.trim() },
      {
        onSuccess: () => {
          if (andNext) select(unlabelled.find((f) => f.id !== current));
        },
      },
    );
  }

  return (
    <section aria-label="Plots" className="space-y-3">
      <h2 className="text-lg font-semibold">Khasra plots ({features.length})</h2>
      {editable && RASTER.has(version.source_format) && view.data?.bbox ? (
        <AutoExtract version={version} plotCount={features.length} />
      ) : null}
      {editable && unlabelled.length > 0 ? (
        <div className="flex flex-wrap items-center gap-2 rounded border border-amber-400 bg-amber-50 p-2 text-sm">
          <span>
            <strong>{unlabelled.length}</strong> detected plot(s) still need a Khasra number. Read the number on the
            map and type it in.
          </span>
          <button type="button" onClick={nextUnlabelled} className="rounded bg-amber-700 px-3 py-1 text-white">
            Next unlabelled plot
          </button>
        </div>
      ) : null}
      {view.data && !view.data.bbox ? (
        <p>Georeference the map (or import plots) before digitizing.</p>
      ) : (
        <div ref={container} className="h-[55vh] w-full rounded border" data-testid="plot-editor-map" />
      )}

      {editable ? (
        <div className="flex flex-wrap items-center gap-2 text-sm">
          {!drawing ? (
            <button type="button" onClick={() => { setDrawing(true); setVertices([]); }} className="rounded bg-slate-700 px-3 py-1 text-white">
              Draw new plot
            </button>
          ) : (
            <>
              <span className="text-red-700">Click the corners of the plot ({vertices.length} points)</span>
              <input aria-label="New Khasra number" placeholder="Khasra number" value={newNumber} onChange={(e) => { setNewNumber(e.target.value); }} className="w-32 rounded border px-2 py-1" />
              <button type="button" disabled={vertices.length < 3 || !newNumber.trim()} onClick={finishPolygon} className="rounded bg-green-800 px-3 py-1 text-white disabled:opacity-50">
                Save plot
              </button>
              <button type="button" onClick={() => { setVertices((v) => v.slice(0, -1)); }} className="rounded border px-2 py-1">Undo point</button>
              <button type="button" onClick={() => { setDrawing(false); setVertices([]); }} className="rounded border px-2 py-1">Cancel</button>
            </>
          )}
        </div>
      ) : null}
      {createPlot.isError ? <p role="alert" className="text-red-700">{errorMessage(createPlot.error)}</p> : null}

      {selectedPlot ? (
        <div className="flex flex-wrap items-center gap-2 rounded border border-yellow-400 bg-yellow-50 p-2 text-sm" aria-label="Selected plot">
          <strong>Khasra {selectedPlot.properties.khasra_number}</strong>
          <span>{Math.round(selectedPlot.properties.area_sq_m ?? 0)} m² · {selectedPlot.properties.validation_status}</span>
          {editable ? (
            <>
              <input
                aria-label="Rename Khasra number"
                autoFocus
                value={rename}
                placeholder="Khasra number"
                onChange={(e) => { setRename(e.target.value); }}
                onKeyDown={(e) => { if (e.key === 'Enter') saveRename(unlabelled.length > 0); }}
                className="w-28 rounded border px-2"
              />
              <button type="button" onClick={() => { saveRename(false); }} className="rounded border px-2">Rename</button>
              {unlabelled.length > 0 ? (
                <button type="button" onClick={() => { saveRename(true); }} className="rounded border px-2">Save &amp; next</button>
              ) : null}
              <span className="text-xs text-slate-500">{selectedPlot.properties.digitization_method.replace('_', ' ')}</span>
              <button type="button" onClick={() => { if (window.confirm('Delete this plot?')) deletePlot.mutate(selectedPlot.id); }} className="rounded border border-red-400 px-2 text-red-700">Delete</button>
            </>
          ) : null}
          {updatePlot.isError ? <span role="alert">{errorMessage(updatePlot.error)}</span> : null}
        </div>
      ) : null}

      {canVerify && editable && unverified.length > 0 ? (
        <div className="space-y-1 rounded border p-2 text-sm">
          <p className="font-medium">
            Verify plots against the source map ({unverified.length} unverified). You cannot verify plots you drew yourself.
          </p>
          <label className="block">
            <input
              type="checkbox"
              checked={checked.size === unverified.length}
              onChange={(e) => { setChecked(e.target.checked ? new Set(unverified.map((f) => f.id)) : new Set()); }}
            />{' '}
            Select all {unverified.length}
          </label>
          <ul className="max-h-40 overflow-auto">
            {unverified.map((f) => (
              <li key={f.id}>
                <label>
                  <input
                    type="checkbox"
                    checked={checked.has(f.id)}
                    onChange={(e) => {
                      const next = new Set(checked);
                      if (e.target.checked) next.add(f.id);
                      else next.delete(f.id);
                      setChecked(next);
                    }}
                  />{' '}
                  {f.properties.khasra_number}
                </label>
              </li>
            ))}
          </ul>
          <button type="button" disabled={checked.size === 0} onClick={() => { verify.mutate([...checked]); }} className="rounded bg-green-800 px-3 py-1 text-white disabled:opacity-50">
            Mark selected as verified
          </button>
          {verify.isError ? <p role="alert" className="text-red-700">{errorMessage(verify.error)}</p> : null}
        </div>
      ) : null}
    </section>
  );
}

interface ExtractResult {
  imported?: number;
  ocr?: string;
  ocr_numbered?: number;
  unlabelled?: number;
  note?: string;
}

function AutoExtract({ version, plotCount }: { version: MapVersion; plotCount: number }) {
  const queryClient = useQueryClient();
  const { jobs, busy } = useMapVersion(version.id);
  const [ocr, setOcr] = useState(true);
  const [threshold, setThreshold] = useState('');
  const run = useMutation({
    mutationFn: () =>
      apiRequest<Job>(`/admin/maps/${version.id}/plots/extract`, {
        method: 'POST',
        json: {
          ocr,
          replace_existing: plotCount > 0,
          ...(threshold ? { line_threshold: Number(threshold) } : {}),
        },
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['admin', 'jobs', version.id] }),
  });
  const last = jobs.data?.find((j) => j.job_type === 'plot_extraction');
  const result = (last?.result ?? null) as ExtractResult | null;
  return (
    <details className="rounded border border-green-700 p-2 text-sm" open={plotCount === 0}>
      <summary className="cursor-pointer font-medium">Auto-detect plots from the map image</summary>
      <p className="mt-1 text-slate-600">
        Finds plot outlines between the map&apos;s boundary lines and reads plot numbers with OCR. Results are drafts:
        check outlines, type numbers the OCR could not read, then a reviewer verifies them.
      </p>
      <div className="mt-2 flex flex-wrap items-center gap-3">
        <label><input type="checkbox" checked={ocr} onChange={(e) => { setOcr(e.target.checked); }} /> Read Khasra numbers (OCR)</label>
        <label>
          Line darkness (20–240, blank = automatic)
          <input aria-label="Line threshold" type="number" min={20} max={240} value={threshold} onChange={(e) => { setThreshold(e.target.value); }} className="ml-1 w-20 rounded border px-1" />
        </label>
        <button
          type="button"
          disabled={busy || run.isPending}
          onClick={() => {
            if (plotCount === 0 || window.confirm(`Replace all ${String(plotCount)} existing plots with detected plots?`)) run.mutate();
          }}
          className="rounded bg-green-800 px-3 py-1 text-white disabled:opacity-50"
        >
          {busy ? 'Detecting…' : plotCount > 0 ? 'Re-detect (replaces plots)' : 'Auto-detect plots'}
        </button>
      </div>
      {run.isError ? <p role="alert" className="text-red-700">{errorMessage(run.error)}</p> : null}
      {last?.status === 'failed' ? <p role="alert" className="text-red-700">Detection failed: {last.error_message}</p> : null}
      {last?.status === 'succeeded' && result ? (
        <p role="status" className="mt-1">
          Detected <strong>{result.imported}</strong> plots · numbers read by OCR: <strong>{result.ocr_numbered ?? 0}</strong> ·
          still to number: <strong>{result.unlabelled ?? 0}</strong> · OCR {result.ocr}
        </p>
      ) : null}
    </details>
  );
}

export function VectorImport({ version }: { version: MapVersion }) {
  const queryClient = useQueryClient();
  const layer = ((version.source_metadata?.layers ?? []) as { fields?: string[]; embedded_crs?: { epsg?: number } | null }[])[0];
  const embedded = layer?.embedded_crs?.epsg;
  const [field, setField] = useState(layer?.fields?.[0] ?? '');
  const [crs, setCrs] = useState(embedded ? `EPSG:${String(embedded)}` : '');
  const importPlots = useMutation({
    mutationFn: () =>
      apiRequest(`/admin/maps/${version.id}/digitization`, {
        method: 'POST',
        json: { khasra_field: field, source_crs: crs.trim(), replace_existing: version.processing_status === 'digitized' },
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['admin'] }),
  });
  if (!layer) return null;
  return (
    <section aria-label="Import plots" className="space-y-2 rounded border p-3 text-sm">
      <h2 className="text-lg font-semibold">Import plots from this file</h2>
      <p className="text-slate-600">Imported plots are unverified until a reviewer checks them against the source map.</p>
      <label className="block">
        Field holding the Khasra number
        <select value={field} onChange={(e) => { setField(e.target.value); }} className="ml-2 rounded border px-1">
          {layer.fields?.map((f) => <option key={f}>{f}</option>)}
        </select>
      </label>
      <label className="block">
        Source CRS {embedded ? `(file declares EPSG:${String(embedded)} — confirm it)` : '(file declares none — required)'}
        <input aria-label="Source CRS" value={crs} onChange={(e) => { setCrs(e.target.value); }} placeholder="EPSG:4326" className="ml-2 w-32 rounded border px-2 font-mono" />
      </label>
      {importPlots.isError ? <p role="alert" className="text-red-700">{errorMessage(importPlots.error)}</p> : null}
      <button type="button" disabled={!field || !crs} onClick={() => { importPlots.mutate(); }} className="rounded bg-green-800 px-3 py-1 text-white">
        {version.processing_status === 'digitized' ? 'Re-import (replaces plots)' : 'Import plots'}
      </button>
    </section>
  );
}
