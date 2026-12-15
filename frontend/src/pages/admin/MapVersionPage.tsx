import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { Link, useParams } from 'react-router';

import { hasRole, useMapVersion, type ValidationReport } from '../../api/admin';
import { apiRequest, errorMessage } from '../../api/client';
import { GeorefWorkspace } from '../../components/admin/GeorefWorkspace';
import { PlotEditor, VectorImport } from '../../components/admin/PlotEditor';
import { useCurrentUser } from '../../lib/auth';

const RASTER = new Set(['pdf', 'jpeg', 'png', 'tiff']);

export function MapVersionPage() {
  const { mapId = '' } = useParams();
  const { version, jobs, busy } = useMapVersion(mapId);
  const me = useCurrentUser();
  const queryClient = useQueryClient();
  const [ack, setAck] = useState(false);
  const isEditor = hasRole(me.data, 'admin', 'gis_operator');

  const validate = useMutation({
    mutationFn: () => apiRequest<ValidationReport>(`/admin/maps/${mapId}/validate`, { method: 'POST' }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['admin', 'map', mapId] }),
  });
  const publish = useMutation({
    mutationFn: () => apiRequest(`/admin/maps/${mapId}/publish`, { method: 'POST', json: { acknowledge_warnings: ack } }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['admin'] }),
  });
  const reprocess = useMutation({
    mutationFn: () => apiRequest(`/admin/maps/${mapId}/process`, { method: 'POST' }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['admin', 'jobs', mapId] }),
  });

  if (version.isError) return <p role="alert">{errorMessage(version.error)}</p>;
  const v = version.data;
  if (!v) return <p aria-busy="true">Loading…</p>;

  const draft = v.publication_status === 'draft';
  const raster = RASTER.has(v.source_format);
  const canGeoref = raster && (v.processing_status === 'converted' || v.processing_status === 'georeferenced');
  const canDigitize = raster ? v.processing_status === 'georeferenced' : v.processing_status === 'digitized';
  const report = validate.data;

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-2xl font-bold">
          Map version v{v.version_number} — {v.original_filename}
        </h1>
        <p className="text-sm text-slate-700">
          Processing <strong>{v.processing_status}</strong> · Validation <strong>{v.validation_status}</strong> ·
          Publication <strong>{v.publication_status}</strong> · CRS <strong>{v.source_crs ?? 'not confirmed'}</strong>
          {busy ? ' · working…' : ''}
        </p>
        <p className="text-xs text-slate-500">
          SHA-256 {v.original_sha256.slice(0, 16)}… · {(v.original_size_bytes / 1024).toFixed(0)} KB ·{' '}
          <Link to={-1 as unknown as string} className="underline">back</Link>
        </p>
      </div>

      <details className="rounded border p-2 text-sm" open={busy}>
        <summary className="cursor-pointer font-medium">Processing jobs ({jobs.data?.length ?? 0})</summary>
        <ul className="mt-1 space-y-1">
          {jobs.data?.map((j) => (
            <li key={j.id}>
              <span className="font-mono">{j.job_type}</span>: <strong>{j.status}</strong> ({j.progress}%)
              {j.error_message ? <span className="text-red-700"> — {j.error_message}</span> : null}
            </li>
          ))}
        </ul>
        {v.processing_status === 'failed' && isEditor ? (
          <button type="button" onClick={() => { reprocess.mutate(); }} className="mt-2 rounded border px-2">
            Retry processing
          </button>
        ) : null}
        {Array.isArray(v.source_metadata?.warnings) && v.source_metadata.warnings.length > 0 ? (
          <ul className="mt-2 list-disc pl-5 text-amber-800">
            {(v.source_metadata.warnings as string[]).map((w) => <li key={w}>{w}</li>)}
          </ul>
        ) : null}
      </details>

      {canGeoref ? <GeorefWorkspace version={v} editable={draft && isEditor} /> : null}
      {!raster && draft && isEditor && (v.processing_status === 'converted' || v.processing_status === 'digitized') ? (
        <VectorImport version={v} />
      ) : null}
      {canDigitize || !draft ? <PlotEditor version={v} editable={draft && isEditor} /> : null}

      {draft && canDigitize ? (
        <section aria-label="Validate and publish" className="space-y-2 rounded border p-3">
          <h2 className="text-lg font-semibold">Validate and publish</h2>
          <button type="button" onClick={() => { validate.mutate(); }} disabled={validate.isPending} className="rounded bg-slate-700 px-3 py-1 text-white">
            Run validation
          </button>
          {validate.isError ? <p role="alert">{errorMessage(validate.error)}</p> : null}
          {report ? (
            <div className="text-sm">
              <p>
                {report.plot_count} plots · <strong>{report.errors.length}</strong> errors ·{' '}
                <strong>{report.warnings.length}</strong> warnings
              </p>
              <ul className="list-disc pl-5">
                {report.errors.map((i, n) => <li key={`e${String(n)}`} className="text-red-800">{i.message}</li>)}
                {report.warnings.map((i, n) => <li key={`w${String(n)}`} className="text-amber-800">{i.message}</li>)}
              </ul>
            </div>
          ) : null}
          {hasRole(me.data, 'admin') ? (
            <div className="space-y-1 border-t pt-2">
              {v.validation_status === 'warnings' ? (
                <label className="block text-sm">
                  <input type="checkbox" checked={ack} onChange={(e) => { setAck(e.target.checked); }} /> I have reviewed the warnings
                </label>
              ) : null}
              <button
                type="button"
                disabled={!(v.validation_status === 'valid' || (v.validation_status === 'warnings' && ack))}
                onClick={() => { publish.mutate(); }}
                className="rounded bg-green-800 px-3 py-1 text-white disabled:opacity-50"
              >
                Publish this version
              </button>
              <p className="text-xs text-slate-600">
                Publishing makes this version the village&apos;s GPS lookup data and supersedes the previous one.
              </p>
              {publish.isError ? <p role="alert" className="text-red-700">{errorMessage(publish.error)}</p> : null}
              {publish.isSuccess ? <p role="status">Published.</p> : null}
            </div>
          ) : null}
        </section>
      ) : null}
    </div>
  );
}
