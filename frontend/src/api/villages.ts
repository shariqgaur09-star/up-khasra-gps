import { keepPreviousData, useQuery } from '@tanstack/react-query';

import { apiGet } from './client';

export type OnboardingStatus =
  | 'pending_map'
  | 'map_uploaded'
  | 'georeferencing'
  | 'digitizing'
  | 'validating'
  | 'published'
  | 'suspended';

export interface AdminUnit {
  code: string;
  name: string;
}

export interface VillageSummary {
  village_id: string;
  name: string;
  country: string;
  state: AdminUnit;
  district: AdminUnit;
  tehsil: AdminUnit;
  onboarding_status: OnboardingStatus;
  is_active: boolean;
  has_published_map: boolean;
}

export interface VillageDetail extends VillageSummary {
  lgd_code: string | null;
  aliases: { alias: string; language: string | null }[];
  boundary_available: boolean;
  published_map_version: { map_version_id: string; version_number: number; published_at: string | null } | null;
  updated_at: string;
}

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface VillageListParams {
  limit: number;
  offset: number;
  q?: string;
}

export function fetchVillages(params: VillageListParams, signal?: AbortSignal) {
  const qs = new URLSearchParams({ limit: String(params.limit), offset: String(params.offset) });
  if (params.q) qs.set('q', params.q);
  return apiGet<Page<VillageSummary>>(`/villages?${qs.toString()}`, signal ? { signal } : {});
}

export function useVillages(params: VillageListParams) {
  return useQuery({
    queryKey: ['villages', params],
    queryFn: ({ signal }) => fetchVillages(params, signal),
    placeholderData: keepPreviousData,
  });
}

export const STATUS_LABELS: Record<OnboardingStatus, string> = {
  pending_map: 'Awaiting map',
  map_uploaded: 'Map uploaded',
  georeferencing: 'Georeferencing',
  digitizing: 'Digitizing plots',
  validating: 'Validating',
  published: 'Available',
  suspended: 'Suspended',
};
