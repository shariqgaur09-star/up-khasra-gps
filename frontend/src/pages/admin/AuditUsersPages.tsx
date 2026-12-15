import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState, type SyntheticEvent } from 'react';

import type { AdminUser, AuditEntry, Role } from '../../api/admin';
import { apiRequest, errorMessage } from '../../api/client';
import type { Page } from '../../api/villages';
import { formRaw, formText } from '../../lib/forms';

const ROLES: Role[] = ['super_admin', 'admin', 'gis_operator', 'reviewer'];
const PAGE = 50;

export function AuditPage() {
  const [offset, setOffset] = useState(0);
  const [action, setAction] = useState('');
  const logs = useQuery({
    queryKey: ['admin', 'audit', offset, action],
    queryFn: ({ signal }) =>
      apiRequest<Page<AuditEntry>>(
        `/admin/audit-logs?limit=${String(PAGE)}&offset=${String(offset)}${action ? `&action=${encodeURIComponent(action)}` : ''}`,
        { signal },
      ),
  });
  return (
    <div className="space-y-3">
      <h1 className="text-2xl font-bold">Audit log</h1>
      <input
        aria-label="Filter by action"
        placeholder="Action prefix, e.g. map. or auth.login_failed"
        value={action}
        onChange={(e) => { setAction(e.target.value); setOffset(0); }}
        className="w-full rounded border px-3 py-2"
      />
      {logs.isError ? <p role="alert">{errorMessage(logs.error)}</p> : null}
      <table className="w-full text-left text-xs">
        <thead>
          <tr className="border-b"><th>When</th><th>Who</th><th>Action</th><th>Entity</th><th>Details</th></tr>
        </thead>
        <tbody>
          {logs.data?.items.map((e) => (
            <tr key={e.id} className="border-b align-top">
              <td className="whitespace-nowrap py-1">{new Date(e.occurred_at).toLocaleString()}</td>
              <td>{e.actor_email ?? 'system'}</td>
              <td className="font-mono">{e.action}</td>
              <td className="font-mono">{e.entity_type} {e.entity_id?.slice(0, 24)}</td>
              <td>
                <details>
                  <summary className="cursor-pointer">view</summary>
                  <pre className="max-w-md overflow-auto whitespace-pre-wrap">{JSON.stringify({ before: e.before, after: e.after, ip: e.ip_address, request: e.request_id }, null, 1)}</pre>
                </details>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="flex gap-2 text-sm">
        <button type="button" disabled={offset === 0} onClick={() => { setOffset(Math.max(0, offset - PAGE)); }} className="rounded border px-2 disabled:opacity-40">Newer</button>
        <button type="button" disabled={!logs.data || offset + PAGE >= logs.data.total} onClick={() => { setOffset(offset + PAGE); }} className="rounded border px-2 disabled:opacity-40">Older</button>
        <span>{logs.data?.total ?? 0} entries</span>
      </div>
    </div>
  );
}

export function UsersPage() {
  const queryClient = useQueryClient();
  const users = useQuery({
    queryKey: ['admin', 'users'],
    queryFn: ({ signal }) => apiRequest<AdminUser[]>('/admin/users', { signal }),
  });
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['admin', 'users'] });
  const create = useMutation({
    mutationFn: (body: unknown) => apiRequest('/admin/users', { method: 'POST', json: body }),
    onSuccess: refresh,
  });
  const update = useMutation({
    mutationFn: ({ id, body }: { id: string; body: unknown }) => apiRequest(`/admin/users/${id}`, { method: 'PATCH', json: body }),
    onSuccess: refresh,
  });

  function onCreate(e: SyntheticEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    create.mutate(
      {
        email: formText(f, 'email'),
        full_name: formText(f, 'full_name'),
        password: formRaw(f, 'password'),
        roles: ROLES.filter((r) => f.get(`role-${r}`)),
      },
      { onSuccess: () => { (e.target as HTMLFormElement).reset(); } },
    );
  }

  return (
    <div className="space-y-4">
      <h1 className="text-2xl font-bold">Users and roles</h1>
      {users.isError ? <p role="alert">{errorMessage(users.error)}</p> : null}
      {update.isError ? <p role="alert" className="text-red-700">{errorMessage(update.error)}</p> : null}
      <table className="w-full text-left text-sm">
        <thead><tr className="border-b"><th>User</th><th>Roles</th><th>Active</th></tr></thead>
        <tbody>
          {users.data?.map((u) => (
            <tr key={u.id} className="border-b align-top">
              <td className="py-1">{u.full_name}<div className="text-xs text-slate-500">{u.email}</div></td>
              <td>
                {ROLES.map((r) => (
                  <label key={r} className="mr-2 inline-block text-xs">
                    <input
                      type="checkbox"
                      checked={u.roles.includes(r)}
                      onChange={(e) => {
                        const roles = e.target.checked ? [...u.roles, r] : u.roles.filter((x) => x !== r);
                        if (roles.length > 0) update.mutate({ id: u.id, body: { roles } });
                      }}
                    />{' '}
                    {r}
                  </label>
                ))}
              </td>
              <td>
                <input type="checkbox" aria-label={`Active ${u.email}`} checked={u.is_active} onChange={(e) => { update.mutate({ id: u.id, body: { is_active: e.target.checked } }); }} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <form onSubmit={onCreate} className="space-y-2 rounded border p-3 text-sm" aria-label="Create user">
        <h2 className="font-semibold">Create a user</h2>
        <input name="email" type="email" required placeholder="email" className="w-full rounded border px-2 py-1" />
        <input name="full_name" required placeholder="full name" className="w-full rounded border px-2 py-1" />
        <input name="password" type="password" required minLength={12} placeholder="initial password (12+ characters)" className="w-full rounded border px-2 py-1" />
        <div>{ROLES.map((r) => <label key={r} className="mr-3"><input type="checkbox" name={`role-${r}`} /> {r}</label>)}</div>
        {create.isError ? <p role="alert" className="text-red-700">{errorMessage(create.error)}</p> : null}
        <button type="submit" className="rounded bg-green-800 px-3 py-1 text-white">Create user</button>
      </form>
    </div>
  );
}
