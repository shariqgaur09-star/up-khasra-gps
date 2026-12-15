import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useSyncExternalStore } from 'react';

import type { CurrentUser } from '../api/admin';
import { apiRequest, getToken, onTokenChange, setToken } from '../api/client';

export function useToken(): string | null {
  return useSyncExternalStore(onTokenChange, getToken, () => null);
}

export function useCurrentUser() {
  const token = useToken();
  const queryClient = useQueryClient();
  useEffect(() => {
    if (!token) queryClient.removeQueries({ queryKey: ['admin'] });
  }, [token, queryClient]);
  return useQuery({
    queryKey: ['admin', 'me', token],
    queryFn: ({ signal }) => apiRequest<CurrentUser>('/auth/me', { signal }),
    enabled: token !== null,
    staleTime: 60_000,
  });
}

export function logout(): void {
  setToken(null);
}
