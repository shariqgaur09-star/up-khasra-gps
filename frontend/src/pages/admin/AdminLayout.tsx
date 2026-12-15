import { useMutation } from '@tanstack/react-query';
import { useState, type SyntheticEvent } from 'react';
import { Link, NavLink, Navigate, Outlet, useLocation, useNavigate } from 'react-router';

import { hasRole, login } from '../../api/admin';
import { errorMessage, setToken } from '../../api/client';
import { RequireAuth } from '../../components/admin/RequireAuth';
import { logout, useCurrentUser, useToken } from '../../lib/auth';

export function AdminLayout() {
  const me = useCurrentUser();
  const link = ({ isActive }: { isActive: boolean }) =>
    isActive ? 'font-semibold text-green-900' : 'text-green-800 underline';
  return (
    <RequireAuth>
      <div className="space-y-4">
        <nav aria-label="Admin" className="flex flex-wrap items-center gap-4 rounded-lg bg-slate-100 p-3 text-sm">
          <span className="font-semibold">Admin</span>
          <NavLink to="/admin" end className={link}>
            Villages
          </NavLink>
          <NavLink to="/admin/bhunaksha" className={link}>
            Bhu-Naksha import
          </NavLink>
          {hasRole(me.data, 'admin') ? (
            <NavLink to="/admin/audit" className={link}>
              Audit log
            </NavLink>
          ) : null}
          {hasRole(me.data, 'super_admin') ? (
            <NavLink to="/admin/users" className={link}>
              Users
            </NavLink>
          ) : null}
          <span className="ml-auto text-slate-600">
            {me.data?.email} ({me.data?.roles.join(', ')})
          </span>
          <button type="button" onClick={logout} className="rounded border px-2 py-1">
            Sign out
          </button>
        </nav>
        <Outlet />
      </div>
    </RequireAuth>
  );
}

export function LoginPage() {
  const token = useToken();
  const navigate = useNavigate();
  const location = useLocation();
  const from = (location.state as { from?: string } | null)?.from ?? '/admin';
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const mutation = useMutation({
    mutationFn: () => login(email.trim(), password),
    onSuccess: (t) => {
      setToken(t);
      void navigate(from, { replace: true });
    },
  });

  if (token) return <Navigate to={from} replace />;

  function onSubmit(e: SyntheticEvent<HTMLFormElement>) {
    e.preventDefault();
    mutation.mutate();
  }

  return (
    <form onSubmit={onSubmit} className="mx-auto max-w-sm space-y-3 py-6" aria-label="Sign in">
      <h1 className="text-2xl font-bold">Administrator sign in</h1>
      <label className="block">
        <span className="text-sm">Email or username</span>
        <input
          type="text"
          required
          autoComplete="username"
          value={email}
          onChange={(e) => {
            setEmail(e.target.value);
          }}
          className="mt-1 w-full rounded-md border border-slate-300 px-3 py-2"
        />
      </label>
      <label className="block">
        <span className="text-sm">Password</span>
        <input
          type="password"
          required
          autoComplete="current-password"
          value={password}
          onChange={(e) => {
            setPassword(e.target.value);
          }}
          className="mt-1 w-full rounded-md border border-slate-300 px-3 py-2"
        />
      </label>
      {mutation.isError ? (
        <p role="alert" className="text-red-700">
          {errorMessage(mutation.error)}
        </p>
      ) : null}
      <button
        type="submit"
        disabled={mutation.isPending}
        className="w-full rounded-md bg-green-800 px-4 py-2 text-white disabled:opacity-60"
      >
        {mutation.isPending ? 'Signing in…' : 'Sign in'}
      </button>
      <p className="text-xs text-slate-600">
        Accounts are created by a super administrator. <Link to="/" className="underline">Back to the public site</Link>
      </p>
    </form>
  );
}
