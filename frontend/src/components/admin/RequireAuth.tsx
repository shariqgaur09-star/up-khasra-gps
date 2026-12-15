import type { ReactNode } from 'react';
import { Navigate, useLocation } from 'react-router';

import { useCurrentUser, useToken } from '../../lib/auth';

/** Admin routes: redirect to the login page when there is no valid session. */
export function RequireAuth({ children }: { children: ReactNode }) {
  const token = useToken();
  const location = useLocation();
  const me = useCurrentUser();
  if (!token || me.isError) {
    return <Navigate to="/admin/login" replace state={{ from: location.pathname }} />;
  }
  if (me.isPending) return <p aria-busy="true">Checking your session…</p>;
  return <>{children}</>;
}
