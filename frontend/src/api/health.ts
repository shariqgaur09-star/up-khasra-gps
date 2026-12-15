import { useQuery } from '@tanstack/react-query';

import { apiGet } from './client';

export type CheckStatus = 'ok' | 'error';

export interface ComponentHealth {
  status: CheckStatus;
  latency_ms: number | null;
  detail: string | null;
}

export interface HealthResponse {
  status: 'ok' | 'degraded';
  app: string;
  version: string;
  environment: string;
  checks: Record<string, ComponentHealth>;
}

export function fetchHealth(signal?: AbortSignal): Promise<HealthResponse> {
  // 503 still carries a valid HealthResponse describing which check failed.
  return apiGet<HealthResponse>('/health', {
    acceptStatuses: [503],
    ...(signal ? { signal } : {}),
  });
}

export function useHealth() {
  return useQuery({
    queryKey: ['health'],
    queryFn: ({ signal }) => fetchHealth(signal),
    refetchInterval: 30_000,
  });
}
