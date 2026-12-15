import { useQuery } from '@tanstack/react-query';

import { apiGet } from './client';
import type { VillageSummary } from './villages';

export type AccuracyClass = 'high' | 'normal' | 'caution' | 'improve' | 'unreliable';

export type LookupStatus =
  | 'match'
  | 'multiple_candidates'
  | 'no_plot'
  | 'improve_accuracy'
  | 'accuracy_too_low'
  | 'ambiguous_village'
  | 'outside_coverage';

export interface GpsFix {
  lat: number;
  lng: number;
  accuracy_m: number;
  accuracy_class: AccuracyClass;
}

export interface PublishedVersionRef {
  map_version_id: string;
  version_number: number;
  published_at: string | null;
}

export interface MapAccuracy {
  georeference_rmse_m: number | null;
  checkpoint_rmse_m: number | null;
  plots_human_verified: boolean;
  official_record_verified: false;
}

export interface PlotCandidate {
  plot_id: string;
  khasra_number: string;
  village_id: string;
  contains_point: boolean;
  distance_m: number;
}

export interface LookupResponse {
  status: LookupStatus;
  message: string;
  gps: GpsFix;
  village: VillageSummary | null;
  village_candidates: VillageSummary[];
  plot: { plot_id: string; khasra_number: string; village_id: string; area_sq_m: number | null } | null;
  candidates: PlotCandidate[];
  map_version: PublishedVersionRef | null;
  map_accuracy: MapAccuracy | null;
  disclaimer: string;
}

export interface PlotDetail {
  plot_id: string;
  khasra_number: string;
  village: VillageSummary;
  area_sq_m: number | null;
  geometry: GeoJSON.Geometry;
  label_point: [number, number];
  neighbours: { plot_id: string; khasra_number: string }[];
  map_version: PublishedVersionRef;
  map_accuracy: MapAccuracy;
  disclaimer: string;
}

export interface VillageMap {
  village_id: string;
  map_version: PublishedVersionRef;
  bbox: [number, number, number, number];
  plots_url: string;
  image: { url: string; coordinates: [number, number][] } | null;
  source_crs: string | null;
  map_accuracy: MapAccuracy;
  attribution: string;
}

export interface PlotProperties {
  plot_id: string;
  khasra_number: string;
  area_sq_m: number | null;
  label_point: [number, number];
}

export type PlotCollection = GeoJSON.FeatureCollection<GeoJSON.Polygon | GeoJSON.MultiPolygon, PlotProperties> & {
  map_version_id: string;
  version_number: number;
};

export interface SearchResponse {
  village_id: string;
  query: string;
  items: { plot_id: string; khasra_number: string; match: 'exact' | 'prefix' }[];
}

export function lookupKhasra(lat: number, lng: number, accuracy: number, signal?: AbortSignal) {
  const qs = new URLSearchParams({ lat: String(lat), lng: String(lng), accuracy: String(accuracy) });
  return apiGet<LookupResponse>(`/khasra/lookup?${qs.toString()}`, signal ? { signal } : {});
}

export function useVillageMap(villageId: string) {
  return useQuery({
    queryKey: ['village-map', villageId],
    queryFn: ({ signal }) => apiGet<VillageMap>(`/villages/${encodeURIComponent(villageId)}/map`, { signal }),
    staleTime: 5 * 60_000,
  });
}

export function useVillagePlots(villageId: string, enabled: boolean) {
  return useQuery({
    queryKey: ['village-plots', villageId],
    queryFn: ({ signal }) =>
      apiGet<PlotCollection>(`/villages/${encodeURIComponent(villageId)}/plots`, { signal }),
    enabled,
    staleTime: 5 * 60_000,
  });
}

export function usePlotDetail(plotId: string | null) {
  return useQuery({
    queryKey: ['plot', plotId],
    queryFn: ({ signal }) => apiGet<PlotDetail>(`/khasra/${encodeURIComponent(plotId ?? '')}`, { signal }),
    enabled: plotId !== null,
  });
}

export function searchKhasra(villageId: string, number: string, signal?: AbortSignal) {
  const qs = new URLSearchParams({ village_id: villageId, number });
  return apiGet<SearchResponse>(`/khasra/search?${qs.toString()}`, signal ? { signal } : {});
}

export const ACCURACY_LABELS: Record<AccuracyClass, string> = {
  high: 'High GPS precision',
  normal: 'Normal GPS precision',
  caution: 'Low GPS precision — use caution',
  improve: 'Poor GPS precision — improve the fix',
  unreliable: 'GPS too imprecise for automatic matching',
};
