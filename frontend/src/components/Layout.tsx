import { useEffect, useSyncExternalStore } from 'react';
import { Link, NavLink, Outlet } from 'react-router';

import { syncSaved } from '../lib/offline';
import { LegalDisclaimer } from './LegalDisclaimer';

function subscribeOnline(cb: () => void) {
  window.addEventListener('online', cb);
  window.addEventListener('offline', cb);
  return () => {
    window.removeEventListener('online', cb);
    window.removeEventListener('offline', cb);
  };
}

function useOnline(): boolean {
  return useSyncExternalStore(subscribeOnline, () => navigator.onLine, () => true);
}

export function Layout() {
  const online = useOnline();
  // Refresh maps saved for offline use whenever connectivity returns (and on start).
  useEffect(() => {
    if (online && typeof indexedDB !== 'undefined') void syncSaved().catch(() => undefined);
  }, [online]);
  return (
    <div className="mx-auto flex min-h-dvh max-w-3xl flex-col px-4">
      <header className="flex items-center gap-3 py-4">
        <img src="/favicon.svg" alt="" className="h-8 w-8" />
        <Link to="/" className="text-lg font-semibold text-green-900">
          UP Khasra GPS
        </Link>
        {!online ? (
          <span role="status" className="rounded bg-amber-200 px-2 py-0.5 text-xs font-medium text-amber-900">
            Offline
          </span>
        ) : null}
        <nav aria-label="Main" className="ml-auto flex gap-3 text-sm">
          <NavLink
            to="/villages"
            className={({ isActive }) => (isActive ? 'font-semibold text-green-900' : 'text-green-800 underline')}
          >
            Villages
          </NavLink>
          <NavLink to="/admin" className="text-slate-500 underline">
            Admin
          </NavLink>
        </nav>
      </header>
      <main className="flex-1 pb-6">
        <Outlet />
      </main>
      <footer className="pb-6">
        <LegalDisclaimer />
      </footer>
    </div>
  );
}
