export interface Position {
  lat: number;
  lng: number;
  accuracy: number;
  timestamp: number;
}

export type GeolocationFailure = 'insecure' | 'unsupported' | 'denied' | 'unavailable' | 'timeout';

export class GeolocationError extends Error {
  readonly reason: GeolocationFailure;

  constructor(reason: GeolocationFailure, message: string) {
    super(message);
    this.name = 'GeolocationError';
    this.reason = reason;
  }
}

/** One high-accuracy fix. Never uses a cached position (maximumAge: 0). */
export function getCurrentPosition(timeoutMs = 20_000): Promise<Position> {
  return new Promise((resolve, reject) => {
    // Browsers only expose location on HTTPS (or localhost); production must use HTTPS.
    if ('isSecureContext' in window && !window.isSecureContext) {
      reject(new GeolocationError('insecure', 'Location requires a secure (HTTPS) connection.'));
      return;
    }
    if (!('geolocation' in navigator)) {
      reject(new GeolocationError('unsupported', 'This device or browser does not support location.'));
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        resolve({
          lat: pos.coords.latitude,
          lng: pos.coords.longitude,
          accuracy: pos.coords.accuracy,
          timestamp: pos.timestamp,
        });
      },
      (err) => {
        const reason: GeolocationFailure =
          err.code === err.PERMISSION_DENIED ? 'denied' : err.code === err.TIMEOUT ? 'timeout' : 'unavailable';
        reject(new GeolocationError(reason, err.message));
      },
      { enableHighAccuracy: true, maximumAge: 0, timeout: timeoutMs },
    );
  });
}
