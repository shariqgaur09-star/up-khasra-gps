import type { LookupResponse } from '../api/lookup';

/** Link to a village map centred on the user's fix, optionally selecting a plot. */
export function mapLink(villageId: string, result: LookupResponse, plotId?: string): string {
  const qs = new URLSearchParams({
    lat: result.gps.lat.toFixed(7),
    lng: result.gps.lng.toFixed(7),
    acc: result.gps.accuracy_m.toFixed(1),
  });
  if (plotId) qs.set('plot', plotId);
  return `/villages/${encodeURIComponent(villageId)}/map?${qs.toString()}`;
}
