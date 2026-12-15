import { describe, expect, it } from 'vitest';

import { BOOKMARKLET, parseExportName } from './bhunaksha';

describe('parseExportName', () => {
  it('reads gis code, CRS and extent from an export file name', () => {
    expect(parseExportName('bhunaksha_13200704110216_EPSG32644_184836_3281719_188131.5_3284219.png')).toEqual({
      gisCode: '13200704110216',
      crs: 'EPSG:32644',
      bbox: [184836, 3281719, 188131.5, 3284219],
    });
    // Browsers add " (1)" to repeated downloads.
    expect(parseExportName('bhunaksha_1_EPSG32644_0_0_10_10 (1).png')?.bbox).toEqual([0, 0, 10, 10]);
  });

  it('rejects other names and empty extents', () => {
    expect(parseExportName('Screenshot 2026-11-22.png')).toBeNull();
    expect(parseExportName('bhunaksha_1_EPSG32644_10_0_10_10.png')).toBeNull();
  });

  it('builds a javascript: bookmarklet', () => {
    expect(BOOKMARKLET.startsWith('javascript:')).toBe(true);
    expect(decodeURIComponent(BOOKMARKLET)).toContain('getVVVVExtentGeoref');
  });
});
