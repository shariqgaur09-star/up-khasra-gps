import { describe, expect, it } from 'vitest';

import { parseLatLng } from './coords';

describe('parseLatLng', () => {
  it('accepts comma, space and semicolon separated pairs', () => {
    expect(parseLatLng('29.6494, 77.7446')).toEqual({ lat: 29.6494, lng: 77.7446 });
    expect(parseLatLng(' 29.6494   77.7446 ')).toEqual({ lat: 29.6494, lng: 77.7446 });
    expect(parseLatLng('-1.5;81')).toEqual({ lat: -1.5, lng: 81 });
  });

  it('rejects malformed or out-of-range input', () => {
    expect(parseLatLng('29.6494')).toBeNull();
    expect(parseLatLng('abc, 77')).toBeNull();
    expect(parseLatLng('95, 77')).toBeNull();
    expect(parseLatLng('29, 181')).toBeNull();
    expect(parseLatLng('1, 2, 3')).toBeNull();
  });
});
