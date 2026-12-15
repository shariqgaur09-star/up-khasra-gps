import { useQuery } from '@tanstack/react-query';

import { apiRequest } from './client';
import type { Page, VillageSummary } from './villages';

export type Role = 'super_admin' | 'admin' | 'gis_operator' | 'reviewer';

export interface CurrentUser {
  id: string;
  email: string;
  full_name: string;
  roles: Role[];
}

export interface Job {
  id: string;
  job_type: 'raster_conversion' | 'vector_inspection' | 'georeference' | 'plot_import' | 'plot_extraction';
  status: 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled';
  progress: number;
  map_version_id: string | null;
  result: Record<string, unknown> | null;
  error_message: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface MapVersion {
  id: string;
  village_map_id: string;
  version_number: number;
  original_filename: string;
  original_mime_type: string;
  original_size_bytes: number;
  original_sha256: string;
  source_format: 'pdf' | 'jpeg' | 'png' | 'tiff' | 'geojson' | 'shapefile_zip';
  source_metadata: Record<string, unknown> | null;
  source_crs: string | null;
  processing_status: 'uploaded' | 'converting' | 'converted' | 'georeferenced' | 'digitized' | 'failed';
  validation_status: 'not_validated' | 'valid' | 'warnings' | 'invalid';
  publication_status: 'draft' | 'published' | 'superseded' | 'withdrawn';
  has_processed_raster: boolean;
  has_preview: boolean;
  created_at: string;
}

export interface VillageMapSheet {
  id: string;
  title: string;
  sheet_reference: string | null;
  source_authority: string | null;
  source_description: string | null;
  versions: MapVersion[];
}

export interface ControlPoint {
  id?: string;
  label: string | null;
  pixel_x: number;
  pixel_y: number;
  ground_x: number;
  ground_y: number;
  ground_crs: string;
  is_check_point: boolean;
  residual_m?: number | null;
}

export interface GeoreferenceResult {
  method: 'affine' | 'embedded';
  target_crs: string;
  control_point_count: number;
  check_point_count: number;
  rmse_m: number | null;
  checkpoint_rmse_m: number | null;
  max_residual_m: number | null;
  points: { id: string; label: string | null; is_check_point: boolean; residual_m: number }[];
  transformation_params: Record<string, unknown>;
  thresholds: { max_rmse_m: number; max_checkpoint_rmse_m: number; min_check_points: number };
  acceptable: boolean;
  problems: string[];
  warnings: string[];
  saved: boolean;
  job: Job | null;
  note: string;
}

export interface ValidationIssue {
  code: string;
  message: string;
  plot_ids?: string[];
  area_sq_m?: number;
  location?: [number, number];
}

export interface ValidationReport {
  validated_at: string;
  plot_count: number;
  errors: ValidationIssue[];
  warnings: ValidationIssue[];
  summary: { errors: Record<string, number>; warnings: Record<string, number> };
}

export interface AdminPlotFeature {
  type: 'Feature';
  id: string;
  geometry: GeoJSON.Polygon | GeoJSON.MultiPolygon;
  properties: {
    plot_id: string;
    khasra_number: string;
    area_sq_m: number | null;
    validation_status: 'unverified' | 'verified' | 'invalid';
    digitization_method: string;
    verified_at: string | null;
  };
}

export interface MapView {
  map_version_id: string;
  bbox: [number, number, number, number] | null;
  image: { url: string; coordinates: [number, number][] } | null;
  source_crs: string | null;
}

export interface AuditEntry {
  id: number;
  occurred_at: string;
  actor_email: string | null;
  action: string;
  entity_type: string;
  entity_id: string | null;
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
  ip_address: string | null;
  request_id: string | null;
}

export interface AdminUser {
  id: string;
  email: string;
  full_name: string;
  roles: Role[];
  is_active: boolean;
  last_login_at: string | null;
  created_at: string;
}

export const ACTIVE_JOB = new Set<Job['status']>(['queued', 'running']);

export function hasRole(user: CurrentUser | null | undefined, ...roles: Role[]): boolean {
  if (!user) return false;
  return user.roles.includes('super_admin') || roles.some((r) => user.roles.includes(r));
}

export async function login(email: string, password: string): Promise<string> {
  const form = new URLSearchParams({ username: email, password });
  const res = await apiRequest<{ access_token: string }>('/auth/token', { method: 'POST', form });
  return res.access_token;
}

export function useAdminVillages(q: string) {
  return useQuery({
    queryKey: ['admin', 'villages', q],
    queryFn: ({ signal }) =>
      apiRequest<Page<VillageSummary>>(`/admin/villages?limit=200${q ? `&q=${encodeURIComponent(q)}` : ''}`, { signal }),
  });
}

export function useVillageSheets(villageId: string) {
  return useQuery({
    queryKey: ['admin', 'sheets', villageId],
    queryFn: ({ signal }) => apiRequest<VillageMapSheet[]>(`/admin/villages/${encodeURIComponent(villageId)}/maps`, { signal }),
  });
}

/** Map version, refreshed every 2 s while any of its jobs is queued or running. */
export function useMapVersion(mapId: string) {
  const jobs = useQuery({
    queryKey: ['admin', 'jobs', mapId],
    queryFn: ({ signal }) => apiRequest<Job[]>(`/admin/maps/${mapId}/jobs`, { signal }),
    refetchInterval: (q) => (q.state.data?.some((j) => ACTIVE_JOB.has(j.status)) ? 2000 : false),
  });
  const busy = jobs.data?.some((j) => ACTIVE_JOB.has(j.status)) ?? false;
  const version = useQuery({
    queryKey: ['admin', 'map', mapId],
    queryFn: ({ signal }) => apiRequest<MapVersion>(`/admin/maps/${mapId}`, { signal }),
    refetchInterval: busy ? 2000 : false,
  });
  return { version, jobs, busy };
}
