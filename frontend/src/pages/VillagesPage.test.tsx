import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import type { Page, VillageSummary } from '../api/villages';
import { renderRoute } from '../test/utils';

function village(code: string, name: string, overrides: Partial<VillageSummary> = {}): VillageSummary {
  return {
    village_id: code,
    name,
    country: 'Synthetic',
    state: { code: 'SY', name: 'Synthetic State' },
    district: { code: 'SD', name: 'Synthetic District' },
    tehsil: { code: 'ST', name: 'Synthetic Tehsil' },
    onboarding_status: 'pending_map',
    is_active: true,
    has_published_map: false,
    ...overrides,
  };
}

function respond(page: Page<VillageSummary>) {
  return new Response(JSON.stringify(page), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  });
}

describe('VillagesPage', () => {
  it('lists villages with onboarding status and never claims availability for pending ones', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      respond({
        items: [
          village('SYN-A', 'Synthetic A'),
          village('SYN-B', 'Synthetic B', { onboarding_status: 'published', has_published_map: true }),
        ],
        total: 2,
        limit: 25,
        offset: 0,
      }),
    );
    renderRoute('/villages');

    expect(await screen.findByText('Synthetic A')).toBeInTheDocument();
    const items = screen.getAllByRole('listitem');
    expect(items[0]).toHaveTextContent('Awaiting map');
    expect(items[1]).toHaveTextContent('Available');
    expect(screen.getByText('1–2 of 2')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Previous' })).toBeDisabled();
  });

  it('paginates and searches through the API', async () => {
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockImplementation((input) =>
        Promise.resolve(
          respond({
            items: [village('SYN-X', 'Synthetic X')],
            total: 60,
            limit: 25,
            offset: Number(new URL(input as string, 'http://x').searchParams.get('offset')),
          }),
        ),
      );
    renderRoute('/villages');
    const user = userEvent.setup();

    await screen.findByText('Synthetic X');
    await user.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => {
      expect(fetchSpy).toHaveBeenLastCalledWith('/api/v1/villages?limit=25&offset=25', expect.any(Object));
    });

    await user.type(screen.getByRole('searchbox', { name: 'Search villages' }), ' synth ');
    await user.click(screen.getByRole('button', { name: 'Search' }));
    await waitFor(() => {
      expect(fetchSpy).toHaveBeenLastCalledWith('/api/v1/villages?limit=25&offset=0&q=synth', expect.any(Object));
    });
  });

  it('shows an error when the API fails', async () => {
    vi.spyOn(globalThis, 'fetch').mockRejectedValue(new TypeError('Failed to fetch'));
    renderRoute('/villages');
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load villages');
  });
});
