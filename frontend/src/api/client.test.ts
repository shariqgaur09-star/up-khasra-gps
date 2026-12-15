import { describe, expect, it, vi } from 'vitest';

import { ApiError, apiGet } from './client';
import { mockFetchJson } from '../test/utils';

describe('apiGet', () => {
  it('prefixes the versioned API base path', async () => {
    const spy = mockFetchJson(200, { ok: true });
    await expect(apiGet('/health/live')).resolves.toEqual({ ok: true });
    expect(spy).toHaveBeenCalledWith('/api/v1/health/live', expect.any(Object));
  });

  it('maps the backend error envelope to ApiError', async () => {
    mockFetchJson(404, {
      error: { code: 'not_found', message: 'Village not found', details: null, request_id: 'r1' },
    });
    const err = await apiGet('/x').catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({ status: 404, code: 'not_found', requestId: 'r1' });
  });

  it('returns the body for explicitly accepted error statuses', async () => {
    mockFetchJson(503, { status: 'degraded' });
    await expect(apiGet('/health', { acceptStatuses: [503] })).resolves.toEqual({
      status: 'degraded',
    });
  });

  it('reports network failures as network_error', async () => {
    vi.spyOn(globalThis, 'fetch').mockRejectedValue(new TypeError('Failed to fetch'));
    await expect(apiGet('/health')).rejects.toMatchObject({ code: 'network_error', status: 0 });
  });

  it('handles non-JSON error responses', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('<html>bad gateway</html>', { status: 502 }));
    await expect(apiGet('/health')).rejects.toMatchObject({ code: 'http_error', status: 502 });
  });
});
