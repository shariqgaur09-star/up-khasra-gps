import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState, type SyntheticEvent } from 'react';
import { Link, useParams } from 'react-router';

import { hasRole, useAdminVillages, useVillageSheets } from '../../api/admin';
import { apiRequest, errorMessage } from '../../api/client';
import { BhunakshaSync } from '../../components/admin/BhunakshaSync';
import { STATUS_LABELS } from '../../api/villages';
import { formText } from '../../lib/forms';
import { useCurrentUser } from '../../lib/auth';

const CODE_RE = /^[A-Z0-9]+(-[A-Z0-9]+)*$/;

function Field(props: { label: string; name: string; required?: boolean; pattern?: string; placeholder?: string }) {
  return (
    <label className="block text-sm">
      {props.label}
      <input
        name={props.name}
        required={props.required}
        pattern={props.pattern}
        placeholder={props.placeholder}
        className="mt-1 w-full rounded border border-slate-300 px-2 py-1"
      />
    </label>
  );
}

export function AdminVillagesPage() {
  const [q, setQ] = useState('');
  const villages = useAdminVillages(q);
  const me = useCurrentUser();
  const queryClient = useQueryClient();
  const create = useMutation({
    mutationFn: (body: unknown) => apiRequest('/admin/villages', { method: 'POST', json: body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['admin', 'villages'] }),
  });

  function onCreate(e: SyntheticEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    const v = (k: string) => formText(f, k);
    create.mutate(
      {
        village_code: v('village_code').toUpperCase(),
        name: v('name'),
        country: v('country') || 'India',
        state: { code: v('state_code').toUpperCase(), name: v('state_name') },
        district: { code: v('district_code').toUpperCase(), name: v('district_name') },
        tehsil: { code: v('tehsil_code').toUpperCase(), name: v('tehsil_name') },
        aliases: v('aliases') ? v('aliases').split(',').map((a) => ({ alias: a.trim() })) : [],
      },
      {
        onSuccess: () => {
          (e.target as HTMLFormElement).reset();
        },
      },
    );
  }

  return (
    <div className="space-y-4">
      <h1 className="text-2xl font-bold">Villages</h1>
      <input
        type="search"
        aria-label="Filter villages"
        placeholder="Filter by name or code"
        value={q}
        onChange={(e) => {
          setQ(e.target.value);
        }}
        className="w-full rounded border border-slate-300 px-3 py-2"
      />
      {villages.isError ? <p role="alert">{errorMessage(villages.error)}</p> : null}
      <table className="w-full text-left text-sm">
        <thead>
          <tr className="border-b">
            <th className="py-1">Village</th>
            <th>Tehsil / District</th>
            <th>Status</th>
          </tr>
        </thead>
        <tbody>
          {villages.data?.items.map((v) => (
            <tr key={v.village_id} className="border-b">
              <td className="py-1">
                <Link to={`/admin/villages/${v.village_id}`} className="text-green-800 underline">
                  {v.name}
                </Link>
                <div className="font-mono text-xs text-slate-500">{v.village_id}</div>
              </td>
              <td>
                {v.tehsil.name} / {v.district.name}
              </td>
              <td>
                {STATUS_LABELS[v.onboarding_status]}
                {v.is_active ? '' : ' (inactive)'}
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      {hasRole(me.data, 'admin') ? (
        <details className="rounded-lg border p-3">
          <summary className="cursor-pointer font-medium">Add a village</summary>
          <form onSubmit={onCreate} className="mt-3 grid gap-2 sm:grid-cols-2" aria-label="Add village">
            <Field label="Village code (e.g. UP-SRE-DEO-NAME)" name="village_code" required pattern={CODE_RE.source} />
            <Field label="Village name" name="name" required />
            <Field label="State code" name="state_code" required placeholder="UP" />
            <Field label="State name" name="state_name" required placeholder="Uttar Pradesh" />
            <Field label="District code" name="district_code" required />
            <Field label="District name" name="district_name" required />
            <Field label="Tehsil code" name="tehsil_code" required />
            <Field label="Tehsil name" name="tehsil_name" required />
            <Field label="Country" name="country" placeholder="India" />
            <Field label="Aliases (comma separated)" name="aliases" />
            <div className="sm:col-span-2">
              {create.isError ? (
                <p role="alert" className="text-red-700">
                  {errorMessage(create.error)}
                </p>
              ) : null}
              {create.isSuccess ? <p role="status">Village created (status: awaiting map).</p> : null}
              <button type="submit" className="rounded bg-green-800 px-4 py-2 text-white">
                Create village
              </button>
            </div>
          </form>
        </details>
      ) : null}
    </div>
  );
}

export function AdminVillagePage() {
  const { villageId = '' } = useParams();
  const sheets = useVillageSheets(villageId);
  const me = useCurrentUser();
  const queryClient = useQueryClient();
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['admin', 'sheets', villageId] });

  const upload = useMutation({
    mutationFn: (form: FormData) => apiRequest('/admin/maps/upload', { method: 'POST', form }),
    onSuccess: refresh,
  });
  const rollback = useMutation({
    mutationFn: (mapVersionId: string) =>
      apiRequest(`/admin/villages/${encodeURIComponent(villageId)}/rollback`, {
        method: 'POST',
        json: { map_version_id: mapVersionId },
      }),
    onSuccess: refresh,
  });

  function onUpload(e: SyntheticEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    form.set('village_id', villageId);
    for (const key of ['village_map_id', 'title', 'sheet_reference', 'source_authority', 'source_description']) {
      if (!formText(form, key)) form.delete(key);
    }
    upload.mutate(form);
  }

  return (
    <div className="space-y-4">
      <h1 className="text-2xl font-bold">
        Village <span className="font-mono">{villageId}</span>
      </h1>
      {hasRole(me.data, 'admin', 'gis_operator') ? <BhunakshaSync villageId={villageId} /> : null}
      {sheets.isError ? <p role="alert">{errorMessage(sheets.error)}</p> : null}
      {sheets.data?.length === 0 ? <p>No cadastral map uploaded yet.</p> : null}
      {sheets.data?.map((sheet) => (
        <section key={sheet.id} className="rounded-lg border p-3" aria-label={`Map sheet ${sheet.title}`}>
          <h2 className="font-semibold">{sheet.title}</h2>
          <p className="text-xs text-slate-600">
            {sheet.sheet_reference ?? ''} {sheet.source_authority ? `· Source: ${sheet.source_authority}` : ''}
          </p>
          <table className="mt-2 w-full text-left text-sm">
            <thead>
              <tr className="border-b">
                <th>Version</th>
                <th>File</th>
                <th>Processing</th>
                <th>Validation</th>
                <th>Publication</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {sheet.versions.map((v) => (
                <tr key={v.id} className="border-b">
                  <td className="py-1">
                    <Link to={`/admin/maps/${v.id}`} className="text-green-800 underline">
                      v{v.version_number}
                    </Link>
                  </td>
                  <td>{v.original_filename}</td>
                  <td>{v.processing_status}</td>
                  <td>{v.validation_status}</td>
                  <td>{v.publication_status}</td>
                  <td>
                    {v.publication_status === 'superseded' && hasRole(me.data, 'admin') ? (
                      <button
                        type="button"
                        className="rounded border px-2"
                        onClick={() => {
                          if (window.confirm(`Restore v${String(v.version_number)} as the published map?`)) {
                            rollback.mutate(v.id);
                          }
                        }}
                      >
                        Roll back to this
                      </button>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      ))}
      {rollback.isError ? <p role="alert">{errorMessage(rollback.error)}</p> : null}

      {hasRole(me.data, 'admin', 'gis_operator') ? (
        <form onSubmit={onUpload} className="space-y-2 rounded-lg border p-3" aria-label="Upload map">
          <h2 className="font-semibold">Upload a cadastral map</h2>
          <p className="text-xs text-slate-600">
            PDF, JPEG, PNG, TIFF/GeoTIFF, GeoJSON or Shapefile ZIP. The original is kept permanently.
          </p>
          <input type="file" name="file" required aria-label="Map file" accept=".pdf,.jpg,.jpeg,.png,.tif,.tiff,.geojson,.json,.zip" />
          <label className="block text-sm">
            New version of sheet
            <select name="village_map_id" className="ml-2 rounded border px-2 py-1">
              <option value="">— new sheet —</option>
              {sheets.data?.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.title}
                </option>
              ))}
            </select>
          </label>
          <Field label="Sheet title (new sheet)" name="title" />
          <Field label="Sheet reference" name="sheet_reference" />
          <Field label="Source authority (issuing office)" name="source_authority" />
          {upload.isError ? (
            <p role="alert" className="text-red-700">
              {errorMessage(upload.error)}
            </p>
          ) : null}
          {upload.isSuccess ? <p role="status">Uploaded; processing has started.</p> : null}
          <button type="submit" disabled={upload.isPending} className="rounded bg-green-800 px-4 py-2 text-white">
            {upload.isPending ? 'Uploading…' : 'Upload'}
          </button>
        </form>
      ) : null}
    </div>
  );
}
