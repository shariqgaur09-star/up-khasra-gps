import { useMutation, useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { Link } from 'react-router';

import { apiRequest, errorMessage } from '../../api/client';

interface SyncCreated {
  sync_id: string;
  relay_url_path: string;
  expires_at: string;
}

interface SyncReport {
  map_version_id: string;
  bhunaksha_plot_numbers: number;
  numbers_mapped: number;
  coverage_pct: number;
  still_missing: string[];
  gps_check: {
    points: number;
    correct: number;
    within_1_5m_of_boundary: number;
    wrong: number;
    accuracy_pct: number;
    accuracy_excluding_edges_pct: number;
  };
}

interface SyncView {
  status: 'active' | 'done' | 'failed';
  stage: string;
  progress: number;
  message: string | null;
  map_version_id: string | null;
  report: SyncReport | null;
}

export function BhunakshaSync({ villageId }: { villageId: string }) {
  const [gisCode, setGisCode] = useState('');
  const [copied, setCopied] = useState(false);
  const start = useMutation({
    mutationFn: () =>
      apiRequest<SyncCreated>(`/admin/villages/${encodeURIComponent(villageId)}/bhunaksha-sync`, {
        method: 'POST',
        json: { gis_code: gisCode.trim() },
      }),
  });
  const syncId = start.data?.sync_id;
  const status = useQuery({
    queryKey: ['admin', 'sync', syncId],
    queryFn: ({ signal }) => apiRequest<SyncView>(`/admin/bhunaksha-sync/${syncId ?? ''}`, { signal }),
    enabled: Boolean(syncId),
    refetchInterval: (q) => (q.state.data?.status === 'active' || !q.state.data ? 3000 : false),
  });
  const code = start.data ? `${window.location.origin}${start.data.relay_url_path}` : '';
  const view = status.data;
  const report = view?.report;

  return (
    <section aria-label="Automatic import from Bhu-Naksha" className="space-y-2 rounded-lg border border-green-700 p-3">
      <h2 className="font-semibold">Automatic import from Bhu-Naksha</h2>
      {!start.data ? (
        <form
          className="flex flex-wrap items-end gap-2 text-sm"
          onSubmit={(e) => {
            e.preventDefault();
            start.mutate();
          }}
        >
          <label>
            Bhu-Naksha village code (district + tehsil + village, 14 digits)
            <input
              aria-label="Bhu-Naksha village code"
              value={gisCode}
              onChange={(e) => { setGisCode(e.target.value); }}
              placeholder="13200704110216"
              pattern="\d{14}"
              required
              className="ml-2 w-40 rounded border px-2 py-1 font-mono"
            />
          </label>
          <button type="submit" disabled={start.isPending} className="rounded bg-green-800 px-3 py-1 text-white">
            Start import
          </button>
          <span className="w-full text-xs text-slate-500">
            Gopali = 132 (Saharanpur) + 00704 (Deoband) + 110216 → 13200704110216
          </span>
        </form>
      ) : (
        <div className="space-y-2 text-sm">
          <ol className="list-decimal space-y-1 pl-5">
            <li>
              Copy this one-time code:{' '}
              <code className="break-all rounded bg-slate-100 px-1">{code}</code>{' '}
              <button
                type="button"
                className="rounded border px-2"
                onClick={() => { void navigator.clipboard.writeText(code).then(() => { setCopied(true); }); }}
              >
                {copied ? 'Copied' : 'Copy'}
              </button>
            </li>
            <li>
              On upbhunaksha.gov.in open the page (no village selection needed), click the <strong>Khasra export</strong>{' '}
              bookmark → <strong>Sync with Khasra GPS…</strong> and paste the code. Keep that tab open (about 20–30
              minutes for a large village). The <Link to="/admin/bhunaksha" className="underline">bookmark</Link> is set up once.
            </li>
          </ol>
          {view ? (
            <div role="status" className="space-y-1">
              <div className="h-2 w-full rounded bg-slate-200">
                <div className="h-2 rounded bg-green-700" style={{ width: `${String(view.progress)}%` }} />
              </div>
              <p>
                <strong>{view.status === 'active' ? `${String(view.progress)}%` : view.status}</strong> — {view.message}
              </p>
            </div>
          ) : null}
          {report ? (
            <div className="rounded border border-green-600 bg-green-50 p-2">
              <p>
                Plot numbers mapped: <strong>{report.numbers_mapped}</strong> of {report.bhunaksha_plot_numbers} (
                <strong>{report.coverage_pct}%</strong>)
              </p>
              <p>
                GPS check against Bhu-Naksha: <strong>{report.gps_check.correct}</strong> of {report.gps_check.points} random
                points correct ({report.gps_check.accuracy_pct}%); {report.gps_check.within_1_5m_of_boundary} within 1.5 m of a
                boundary (the app reports those as &quot;possible plots&quot;); {report.gps_check.wrong} wrong.
              </p>
              {report.still_missing.length > 0 ? (
                <p>Not mapped: {report.still_missing.join(', ')}</p>
              ) : null}
              <p>
                Next: <Link to={`/admin/maps/${report.map_version_id}`} className="underline">open the map version</Link>, let a
                reviewer verify, validate and publish.
              </p>
            </div>
          ) : null}
        </div>
      )}
      {start.isError ? <p role="alert" className="text-red-700">{errorMessage(start.error)}</p> : null}
    </section>
  );
}
