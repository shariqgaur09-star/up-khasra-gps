import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';

import { useMapVersion, type ControlPoint, type GeoreferenceResult, type MapVersion } from '../../api/admin';
import { ApiError, apiRequest, errorMessage } from '../../api/client';
import { parseExportName } from '../../lib/bhunaksha';
import { clickToPixel, pixelToDisplay } from '../../lib/georef';

interface Props {
  version: MapVersion;
  editable: boolean;
}

function useAuthedImage(url: string, enabled: boolean): string | null {
  const [src, setSrc] = useState<string | null>(null);
  useEffect(() => {
    if (!enabled) return;
    let objectUrl: string | null = null;
    let cancelled = false;
    void apiRequest<Response>(url, { raw: true })
      .then((r) => r.blob())
      .then((blob) => {
        if (cancelled) return;
        objectUrl = URL.createObjectURL(blob);
        setSrc(objectUrl);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [url, enabled]);
  return src;
}

export function GeorefWorkspace({ version, editable }: Props) {
  const queryClient = useQueryClient();
  const meta = version.source_metadata ?? {};
  const raster = { width: Number(meta.width ?? 0), height: Number(meta.height ?? 0) };
  const embedded = (meta.embedded_crs as { epsg?: number } | null)?.epsg;
  const image = useAuthedImage(`/admin/maps/${version.id}/preview`, version.has_preview);
  const imgRef = useRef<HTMLImageElement>(null);
  const [display, setDisplay] = useState({ width: 1, height: 1 });

  const saved = useQuery({
    queryKey: ['admin', 'gcps', version.id],
    queryFn: ({ signal }) => apiRequest<ControlPoint[]>(`/admin/maps/${version.id}/control-points`, { signal }),
  });
  const [points, setPoints] = useState<ControlPoint[] | null>(null);
  const rows = points ?? saved.data ?? [];
  const [groundCrs, setGroundCrs] = useState('EPSG:4326');
  const [targetCrs, setTargetCrs] = useState(embedded ? `EPSG:${String(embedded)}` : '');
  const [method, setMethod] = useState<'affine' | 'embedded'>('affine');

  const savePoints = useMutation({
    mutationFn: () =>
      apiRequest<ControlPoint[]>(`/admin/maps/${version.id}/control-points`, {
        method: 'POST',
        json: {
          points: rows.map((p) => ({
            label: p.label,
            pixel_x: p.pixel_x,
            pixel_y: p.pixel_y,
            ground_x: p.ground_x,
            ground_y: p.ground_y,
            ground_crs: p.ground_crs,
            is_check_point: p.is_check_point,
          })),
        },
      }),
    onSuccess: (data) => {
      setPoints(null);
      queryClient.setQueryData(['admin', 'gcps', version.id], data);
      void queryClient.invalidateQueries({ queryKey: ['admin', 'map', version.id] });
    },
  });
  const georef = useMutation({
    mutationFn: (dryRun: boolean) =>
      apiRequest<GeoreferenceResult>(`/admin/maps/${version.id}/georeference`, {
        method: 'POST',
        json: { target_crs: targetCrs.trim(), method, dry_run: dryRun },
      }),
    onSuccess: (r) => {
      if (r.saved) void queryClient.invalidateQueries({ queryKey: ['admin'] });
    },
  });

  // Exact Bhu-Naksha export: georeference from the extent in the file name, then detect plots.
  const bhunaksha = parseExportName(version.original_filename);
  const { jobs } = useMapVersion(version.id);
  const [autoJob, setAutoJob] = useState<string | null>(null);
  const extentGeoref = useMutation({
    mutationFn: () =>
      apiRequest<GeoreferenceResult>(`/admin/maps/${version.id}/georeference/extent`, {
        method: 'POST',
        json: { bbox: bhunaksha?.bbox, crs: bhunaksha?.crs },
      }),
    onSuccess: (r) => {
      setAutoJob(r.job?.id ?? null);
      void queryClient.invalidateQueries({ queryKey: ['admin'] });
    },
  });
  const autoExtract = useMutation({
    mutationFn: () =>
      apiRequest(`/admin/maps/${version.id}/plots/extract`, { method: 'POST', json: { ocr: true, replace_existing: true } }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['admin'] }),
  });
  const autoJobStatus = jobs.data?.find((j) => j.id === autoJob)?.status;
  useEffect(() => {
    if (autoJob && autoJobStatus === 'succeeded' && version.processing_status === 'georeferenced' && autoExtract.isIdle) {
      autoExtract.mutate();
    }
  }, [autoJob, autoJobStatus, version.processing_status, autoExtract]);

  function onImageClick(e: React.MouseEvent<HTMLImageElement>) {
    if (!editable || !imgRef.current) return;
    const rect = imgRef.current.getBoundingClientRect();
    const px = clickToPixel({ x: e.clientX - rect.left, y: e.clientY - rect.top }, rect, raster);
    setPoints([
      ...rows,
      { label: `P${String(rows.length + 1)}`, ...px, ground_x: 0, ground_y: 0, ground_crs: groundCrs, is_check_point: false },
    ]);
  }

  const [pasted, setPasted] = useState('');
  const [pasteError, setPasteError] = useState<string | null>(null);

  /** Fill ground coordinates of P1, P2, … in order from pasted "x, y" lines. */
  function applyPasted() {
    const pairs = pasted
      .split(/\n+/)
      .map((line) => line.match(/(-?\d+(?:\.\d+)?)\s*[,;\s]\s*(-?\d+(?:\.\d+)?)/))
      .filter((m): m is RegExpMatchArray => m !== null)
      .map((m) => [Number(m[1]), Number(m[2])] as const);
    if (pairs.length === 0) {
      setPasteError('No "x, y" pairs found');
      return;
    }
    if (pairs.length > rows.length) {
      setPasteError(`${String(pairs.length)} pairs pasted but only ${String(rows.length)} points clicked on the image`);
      return;
    }
    setPasteError(null);
    setPoints(rows.map((p, i) => {
      const pair = pairs[i];
      return pair ? { ...p, ground_x: pair[0], ground_y: pair[1], ground_crs: groundCrs } : p;
    }));
  }

  function update(i: number, patch: Partial<ControlPoint>) {
    setPoints(rows.map((p, j) => (j === i ? { ...p, ...patch } : p)));
  }

  const result = georef.data;
  const fitting = rows.filter((p) => !p.is_check_point).length;
  const missingGround = rows.filter((p) => p.ground_x === 0 && p.ground_y === 0).map((p) => p.label ?? '?');
  const problems = [
    ...(rows.length > 0 && fitting < 3
      ? [`Only ${String(fitting)} control point(s) are used for fitting — at least 3 must NOT be ticked as "Check".`]
      : []),
    ...(missingGround.length > 0
      ? [`Enter ground coordinates for ${missingGround.join(', ')} (they are still 0, 0).`]
      : []),
  ];
  return (
    <section aria-label="Georeferencing" className="space-y-3">
      <h2 className="text-lg font-semibold">Georeferencing</h2>
      {bhunaksha && editable ? (
        <div className="space-y-1 rounded border border-green-700 bg-green-50 p-3 text-sm">
          <p>
            <strong>Bhu-Naksha export detected</strong> (village code {bhunaksha.gisCode}, {bhunaksha.crs}, extent{' '}
            {bhunaksha.bbox.map((n) => n.toFixed(0)).join(', ')}). The map can be georeferenced exactly from this
            extent, without control points.
          </p>
          <button
            type="button"
            disabled={extentGeoref.isPending || (autoJob !== null && !autoExtract.isSuccess && autoJobStatus !== 'failed')}
            onClick={() => { extentGeoref.mutate(); }}
            className="rounded bg-green-800 px-3 py-1 font-semibold text-white disabled:opacity-50"
          >
            {autoJob !== null && !autoExtract.isSuccess && autoJobStatus !== 'failed' ? 'Working…' : 'Georeference & detect plots automatically'}
          </button>
          {autoJobStatus === 'failed' ? <p role="alert" className="text-red-700">Georeferencing job failed; see Processing jobs.</p> : null}
          {extentGeoref.isError ? <p role="alert" className="text-red-700">{errorMessage(extentGeoref.error)}</p> : null}
          {autoExtract.isError ? <p role="alert" className="text-red-700">{errorMessage(autoExtract.error)}</p> : null}
          {autoExtract.isSuccess ? <p role="status">Plot detection started — results appear under Khasra plots.</p> : null}
        </div>
      ) : null}
      <p className="text-sm text-slate-600">
        Click a recognisable point on the map (survey stone, tri-junction, road crossing), then enter its
        surveyed coordinates. Mark some points as <em>check points</em>: they are not used for fitting and
        measure accuracy independently. x = longitude/easting, y = latitude/northing.
      </p>
      {image ? (
        <div className="relative inline-block max-w-full border">
          <img
            ref={imgRef}
            src={image}
            alt="Processed map preview"
            onClick={onImageClick}
            onLoad={(e) => {
              setDisplay({ width: e.currentTarget.clientWidth, height: e.currentTarget.clientHeight });
            }}
            className={`max-h-[60vh] max-w-full ${editable ? 'cursor-crosshair' : ''}`}
          />
          {rows.map((p, i) => {
            const pos = pixelToDisplay(p, display, raster);
            return (
              <span
                key={`${p.label ?? ''}-${String(i)}`}
                className={`pointer-events-none absolute -translate-x-1/2 -translate-y-1/2 rounded-full px-1 text-[10px] font-bold text-white ${p.is_check_point ? 'bg-blue-700' : 'bg-red-700'}`}
                style={{ left: pos.left, top: pos.top }}
              >
                {p.label ?? i + 1}
              </span>
            );
          })}
        </div>
      ) : (
        <p>{version.has_preview ? 'Loading preview…' : 'No preview available yet.'}</p>
      )}

      {editable ? (
        <label className="block text-sm">
          CRS of the coordinates you will type for new points
          <input value={groundCrs} onChange={(e) => { setGroundCrs(e.target.value); }} className="ml-2 w-32 rounded border px-2 py-1 font-mono" />
          <span className="ml-2 text-xs text-slate-500">EPSG:4326 = GPS lat/long; EPSG:32644 = UTM 44N metres</span>
          <button
            type="button"
            onClick={() => { setGroundCrs('EPSG:32644'); setTargetCrs('EPSG:32644'); }}
            className="ml-2 rounded border px-2 py-0.5 text-xs"
            title="Bhu-Naksha shows the coordinate under the mouse (top right) — confirm with your GIS team that it is UTM zone 44N"
          >
            Use Bhu-Naksha coordinates (UTM 44N)
          </button>
        </label>
      ) : null}

      <table className="w-full text-left text-xs" aria-label="Control points">
        <thead>
          <tr className="border-b">
            <th>Label</th><th>Pixel x, y</th><th>Ground x</th><th>Ground y</th><th>CRS</th><th>Check</th><th>Residual</th><th />
          </tr>
        </thead>
        <tbody>
          {rows.map((p, i) => (
            <tr key={`${p.label ?? ''}-${String(i)}`} className="border-b">
              <td><input aria-label={`Label ${String(i + 1)}`} value={p.label ?? ''} disabled={!editable} onChange={(e) => { update(i, { label: e.target.value }); }} className="w-14 border" /></td>
              <td className="font-mono">{p.pixel_x}, {p.pixel_y}</td>
              <td><input aria-label={`Ground x ${String(i + 1)}`} type="number" step="any" value={p.ground_x} disabled={!editable} onChange={(e) => { update(i, { ground_x: Number(e.target.value) }); }} className="w-28 border" /></td>
              <td><input aria-label={`Ground y ${String(i + 1)}`} type="number" step="any" value={p.ground_y} disabled={!editable} onChange={(e) => { update(i, { ground_y: Number(e.target.value) }); }} className="w-28 border" /></td>
              <td className="font-mono">{p.ground_crs}</td>
              <td><input aria-label={`Check point ${String(i + 1)}`} type="checkbox" checked={p.is_check_point} disabled={!editable} onChange={(e) => { update(i, { is_check_point: e.target.checked }); }} /></td>
              <td>{p.residual_m != null ? `${p.residual_m.toFixed(2)} m` : '—'}</td>
              <td>{editable ? <button type="button" onClick={() => { setPoints(rows.filter((_, j) => j !== i)); }} className="text-red-700">✕</button> : null}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {editable && rows.length > 0 ? (
        <div className="space-y-1 rounded border p-2 text-sm">
          <label className="block font-medium" htmlFor="paste-coords">
            Paste coordinates for P1, P2, … (one &quot;x, y&quot; per line, CRS {groundCrs})
          </label>
          <textarea
            id="paste-coords"
            rows={3}
            value={pasted}
            onChange={(e) => { setPasted(e.target.value); }}
            placeholder={'184838.205318, 3284371.086427\n185120.5, 3284010.25'}
            className="w-full rounded border px-2 py-1 font-mono text-xs"
          />
          <button type="button" onClick={applyPasted} className="rounded border px-2 py-0.5">Fill points</button>
          {pasteError ? <span role="alert" className="ml-2 text-red-700">{pasteError}</span> : null}
        </div>
      ) : null}
      {editable && problems.length > 0 ? (
        <ul role="alert" className="list-disc rounded border border-amber-400 bg-amber-50 p-2 pl-6 text-sm text-amber-900">
          {problems.map((p) => <li key={p}>{p}</li>)}
        </ul>
      ) : null}
      {editable ? (
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" disabled={points === null || savePoints.isPending} onClick={() => { savePoints.mutate(); }} className="rounded bg-slate-700 px-3 py-1 text-white disabled:opacity-50">
            Save points
          </button>
          {points !== null ? <span className="text-xs text-amber-700">Unsaved changes</span> : null}
          {savePoints.isError ? (
            <span role="alert" className="text-sm text-red-700">
              {errorMessage(savePoints.error)} {savePoints.error instanceof ApiError ? JSON.stringify(savePoints.error.details) : ''}
            </span>
          ) : null}
        </div>
      ) : null}

      {editable ? (
        <div className="flex flex-wrap items-end gap-2 rounded border p-2">
          <label className="text-sm">
            Method
            <select value={method} onChange={(e) => { setMethod(e.target.value as 'affine' | 'embedded'); }} className="ml-1 rounded border px-1">
              <option value="affine">Affine (control points)</option>
              {embedded ? <option value="embedded">Confirm embedded georeferencing</option> : null}
            </select>
          </label>
          <label className="text-sm">
            Target CRS (metric)
            <input aria-label="Target CRS" required placeholder="EPSG:32644" value={targetCrs} onChange={(e) => { setTargetCrs(e.target.value); }} className="ml-1 w-32 rounded border px-2 py-1 font-mono" />
          </label>
          <button type="button" disabled={!targetCrs || points !== null} onClick={() => { georef.mutate(true); }} className="rounded border px-3 py-1">
            Check residuals
          </button>
          <button type="button" disabled={!targetCrs || points !== null} onClick={() => { georef.mutate(false); }} className="rounded bg-green-800 px-3 py-1 text-white">
            Save georeferencing
          </button>
        </div>
      ) : null}
      {georef.isError ? <p role="alert" className="text-red-700">{errorMessage(georef.error)}</p> : null}
      {result ? (
        <div role="status" className={`rounded border p-2 text-sm ${result.acceptable ? 'border-green-400 bg-green-50' : 'border-red-300 bg-red-50'}`}>
          <p className="font-semibold">
            {result.saved ? 'Saved — GeoTIFF is being generated.' : result.acceptable ? 'Acceptable (not saved yet).' : 'Not acceptable.'}
          </p>
          <p>
            Control RMSE: {result.rmse_m?.toFixed(2) ?? '—'} m (max {result.thresholds.max_rmse_m}) · Check-point RMSE:{' '}
            {result.checkpoint_rmse_m?.toFixed(2) ?? '—'} m (max {result.thresholds.max_checkpoint_rmse_m})
          </p>
          <ul className="list-disc pl-5">
            {result.problems.map((p) => <li key={p} className="text-red-800">{p}</li>)}
            {result.warnings.map((w) => <li key={w} className="text-amber-800">{w}</li>)}
            {result.points.map((p) => (
              <li key={p.id}>{p.label ?? p.id}: {p.residual_m.toFixed(2)} m {p.is_check_point ? '(check)' : ''}</li>
            ))}
          </ul>
          <p className="mt-1 text-xs text-slate-600">{result.note}</p>
        </div>
      ) : null}
    </section>
  );
}
