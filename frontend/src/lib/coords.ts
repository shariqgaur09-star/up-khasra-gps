export interface LatLng {
  lat: number;
  lng: number;
}

/**
 * Parse typed or pasted coordinates such as "29.6494, 77.7446" or "29.6494 77.7446"
 * (latitude first, as Google Maps shows them). Returns null when not valid.
 */
export function parseLatLng(text: string): LatLng | null {
  const parts = text.trim().split(/[\s,;]+/).filter(Boolean);
  if (parts.length !== 2) return null;
  const [lat, lng] = parts.map(Number) as [number, number];
  if (!Number.isFinite(lat) || !Number.isFinite(lng)) return null;
  if (Math.abs(lat) > 90 || Math.abs(lng) > 180) return null;
  return { lat, lng };
}
