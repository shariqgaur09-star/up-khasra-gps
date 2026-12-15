/**
 * Offline support: published village maps saved on the device (IndexedDB) and an
 * on-device lookup used only when the server cannot be reached.
 *
 * Offline results are an estimate from the saved map version and are always labelled
 * with that version and the date it was saved/synchronised. They follow the same rules
 * as the server: a single Khasra is shown only when it is the sole plausible plot.
 */
import booleanPointInPolygon from '@turf/boolean-point-in-polygon';
import pointToPolygonDistance from '@turf/point-to-polygon-distance';

import { apiGet } from '../api/client';
import type { PlotCollection, VillageMap } from '../api/lookup';
import type { VillageDetail } from '../api/villages';

const DB_NAME = 'khasra-offline';
const STORE = 'villages';

export interface SavedVillage {
  village_id: string;
  village: VillageDetail;
  map: VillageMap;
  plots: PlotCollection;
  saved_at: string; // last successful synchronisation (ISO)
}

function openDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = () => {
      req.result.createObjectStore(STORE, { keyPath: 'village_id' });
    };
    req.onsuccess = () => {
      resolve(req.result);
    };
    req.onerror = () => {
      reject(req.error ?? new Error('IndexedDB unavailable'));
    };
  });
}

async function tx<T>(mode: IDBTransactionMode, run: (store: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const db = await openDb();
  try {
    return await new Promise<T>((resolve, reject) => {
      const req = run(db.transaction(STORE, mode).objectStore(STORE));
      req.onsuccess = () => {
        resolve(req.result);
      };
      req.onerror = () => {
        reject(req.error ?? new Error('IndexedDB request failed'));
      };
    });
  } finally {
    db.close();
  }
}

export function saveVillage(v: SavedVillage): Promise<IDBValidKey> {
  return tx('readwrite', (s) => s.put(v));
}

export function listSaved(): Promise<SavedVillage[]> {
  return tx('readonly', (s) => s.getAll() as IDBRequest<SavedVillage[]>);
}

export async function getSaved(villageId: string): Promise<SavedVillage | undefined> {
  return tx('readonly', (s) => s.get(villageId) as IDBRequest<SavedVillage | undefined>);
}

export function removeSaved(villageId: string): Promise<undefined> {
  return tx('readwrite', (s) => s.delete(villageId));
}

/** Download (or refresh) everything needed to use a village offline. */
export async function downloadVillage(villageId: string): Promise<SavedVillage> {
  const id = encodeURIComponent(villageId);
  const [village, map, plots] = await Promise.all([
    apiGet<VillageDetail>(`/villages/${id}`),
    apiGet<VillageMap>(`/villages/${id}/map`),
    apiGet<PlotCollection>(`/villages/${id}/plots`),
  ]);
  const saved: SavedVillage = { village_id: villageId, village, map, plots, saved_at: new Date().toISOString() };
  await saveVillage(saved);
  return saved;
}

/**
 * Re-synchronise saved villages: a new published version replaces the saved one; an
 * unchanged version only updates the "last synchronised" date. Errors leave data intact.
 */
export async function syncSaved(): Promise<{ updated: string[]; failed: string[] }> {
  const updated: string[] = [];
  const failed: string[] = [];
  for (const saved of await listSaved()) {
    try {
      const map = await apiGet<VillageMap>(`/villages/${encodeURIComponent(saved.village_id)}/map`);
      if (map.map_version.map_version_id !== saved.map.map_version.map_version_id) {
        await downloadVillage(saved.village_id);
        updated.push(saved.village_id);
      } else {
        await saveVillage({ ...saved, saved_at: new Date().toISOString() });
      }
    } catch {
      failed.push(saved.village_id);
    }
  }
  return { updated, failed };
}

// ---- offline lookup -----------------------------------------------------------------
// Default UX thresholds (metres); the server's configurable values apply online.
const CAUTION_MAX_M = 20;
const IMPROVE_MAX_M = 50;
const EDGE_TOLERANCE_M = 0.05;

export interface OfflineCandidate {
  plot_id: string;
  khasra_number: string;
  contains_point: boolean;
  distance_m: number;
}

export interface OfflineResult {
  status: 'match' | 'multiple_candidates' | 'improve_accuracy' | 'accuracy_too_low' | 'not_found';
  saved: SavedVillage | null;
  candidates: OfflineCandidate[];
}

export function offlineLookup(lat: number, lng: number, accuracy: number, villages: SavedVillage[]): OfflineResult {
  const point: [number, number] = [lng, lat];
  const radius = Math.max(accuracy, 0.5);
  let best: { saved: SavedVillage; candidates: OfflineCandidate[] } | null = null;
  for (const saved of villages) {
    const [w, s, e, n] = saved.map.bbox;
    const margin = radius / 111_320 / Math.max(Math.cos((lat * Math.PI) / 180), 0.01);
    if (lng < w - margin || lng > e + margin || lat < s - margin || lat > n + margin) continue;
    const candidates: OfflineCandidate[] = [];
    for (const f of saved.plots.features) {
      const inside = booleanPointInPolygon(point, f);
      const distance = inside ? 0 : pointToPolygonDistance(point, f, { units: 'meters' });
      if (inside || distance <= radius) {
        candidates.push({
          plot_id: f.properties.plot_id,
          khasra_number: f.properties.khasra_number,
          contains_point: inside || distance <= EDGE_TOLERANCE_M,
          distance_m: Math.round(distance * 100) / 100,
        });
      }
    }
    candidates.sort((a, b) => Number(b.contains_point) - Number(a.contains_point) || a.distance_m - b.distance_m);
    if (candidates.length > 0 && (!best || candidates[0]?.contains_point)) best = { saved, candidates };
  }
  if (accuracy > IMPROVE_MAX_M) return { status: 'accuracy_too_low', saved: best?.saved ?? null, candidates: [] };
  if (!best || !best.candidates.some((c) => c.contains_point)) {
    return { status: 'not_found', saved: best?.saved ?? null, candidates: best?.candidates ?? [] };
  }
  if (accuracy > CAUTION_MAX_M) return { status: 'improve_accuracy', ...best };
  if (best.candidates.length > 1) return { status: 'multiple_candidates', ...best };
  return { status: 'match', ...best };
}
