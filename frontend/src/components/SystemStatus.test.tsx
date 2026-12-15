import { screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { HealthResponse } from '../api/health';
import { mockFetchJson, renderRoute } from '../test/utils';

const healthy: HealthResponse = {
  status: 'ok',
  app: 'UP Khasra GPS',
  version: '0.1.0',
  environment: 'test',
  checks: {
    database: { status: 'ok', latency_ms: 1, detail: null },
    postgis: { status: 'ok', latency_ms: 1, detail: 'PostGIS 3.6.0' },
    redis: { status: 'ok', latency_ms: 1, detail: null },
  },
};

describe('SystemStatus on the home page', () => {
  it('shows operational status when all checks pass', async () => {
    mockFetchJson(200, healthy);
    renderRoute('/');

    const section = await screen.findByRole('region', { name: 'System status' });
    expect(await within(section).findByText('All systems operational')).toBeInTheDocument();
    expect(within(section).getByTestId('check-postgis')).toHaveTextContent('OK');
    expect(within(section).getByText('API version 0.1.0')).toBeInTheDocument();
  });

  it('shows which dependency failed when the API reports 503 degraded', async () => {
    mockFetchJson(503, {
      ...healthy,
      status: 'degraded',
      checks: { ...healthy.checks, redis: { status: 'error', latency_ms: null, detail: 'ConnectionError' } },
    });
    renderRoute('/');

    expect(await screen.findByText('Service degraded')).toBeInTheDocument();
    expect(screen.getByTestId('check-redis')).toHaveTextContent('Unavailable');
    expect(screen.getByTestId('check-database')).toHaveTextContent('OK');
  });

  it('shows server unreachable on network failure', async () => {
    vi.spyOn(globalThis, 'fetch').mockRejectedValue(new TypeError('Failed to fetch'));
    renderRoute('/');

    expect(await screen.findByText('Server unreachable')).toBeInTheDocument();
  });
});

describe('routing and layout', () => {
  it('always shows the legal disclaimer', () => {
    mockFetchJson(200, healthy);
    renderRoute('/');
    expect(screen.getByRole('note', { name: 'Legal disclaimer' })).toHaveTextContent(
      'does not establish legal ownership',
    );
  });

  it('states that lookup only works in villages with a published map', () => {
    mockFetchJson(200, healthy);
    renderRoute('/');
    expect(screen.getByText('Works only in villages with a published map.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Find my Khasra' })).toHaveAttribute('href', '/locate');
  });

  it('renders a not-found page for unknown routes', () => {
    mockFetchJson(200, healthy);
    renderRoute('/no-such-page');
    expect(screen.getByRole('heading', { name: 'Page not found' })).toBeInTheDocument();
  });
});
