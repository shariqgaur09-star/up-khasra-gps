import { QueryClient } from '@tanstack/react-query';

export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      // By default React Query *pauses* requests while the browser reports offline, which
      // would leave the GPS lookup spinning instead of falling back to saved maps.
      queries: { staleTime: 30_000, refetchOnWindowFocus: false, retry: 1, networkMode: 'offlineFirst' },
      mutations: { networkMode: 'always' },
    },
  });
}
