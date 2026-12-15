import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { getToken, setToken } from '../../api/client';
import { renderRoute } from '../../test/utils';

vi.mock('maplibre-gl', async () => (await import('../../test/fakeMaplibre')).maplibreMock);

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

const me = { id: 'u1', email: 'admin@example.test', full_name: 'Admin', roles: ['admin'] };
const villages = {
  items: [
    {
      village_id: 'SYNTHETIC-ADMIN-VILLAGE',
      name: 'Synthetic Admin Village',
      country: 'Synthetic',
      state: { code: 'SYN', name: 'S' },
      district: { code: 'SYN', name: 'Synthetic District' },
      tehsil: { code: 'SYN', name: 'Synthetic Tehsil' },
      onboarding_status: 'pending_map',
      is_active: true,
      has_published_map: false,
    },
  ],
  total: 1,
  limit: 200,
  offset: 0,
};

afterEach(() => {
  setToken(null);
});

describe('admin authentication', () => {
  it('redirects to sign-in, logs in and shows the village list', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      const url = input as string;
      if (url.endsWith('/auth/token')) {
        const body = init?.body as URLSearchParams;
        return Promise.resolve(
          body.get('password') === 'correct horse battery staple'
            ? json({ access_token: 'tok', token_type: 'bearer', expires_in: 1800 })
            : json({ error: { code: 'unauthorized', message: 'Invalid email or password', details: null, request_id: null } }, 401),
        );
      }
      if (url.endsWith('/auth/me')) return Promise.resolve(json(me));
      if (url.includes('/admin/villages')) return Promise.resolve(json(villages));
      return Promise.resolve(json({}, 404));
    });
    renderRoute('/admin');

    expect(await screen.findByRole('heading', { name: 'Administrator sign in' })).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText('Email or username'), 'admin@example.test');
    await userEvent.type(screen.getByLabelText('Password'), 'wrong');
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Invalid email or password');

    await userEvent.clear(screen.getByLabelText('Password'));
    await userEvent.type(screen.getByLabelText('Password'), 'correct horse battery staple');
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }));

    expect(await screen.findByRole('link', { name: 'Synthetic Admin Village' })).toBeInTheDocument();
    expect(getToken()).toBe('tok');
    const villageCall = fetchSpy.mock.calls.find(([u]) => (u as string).includes('/admin/villages'));
    expect((villageCall?.[1]?.headers as Record<string, string>).Authorization).toBe('Bearer tok');
    // Admin-only navigation is role-aware.
    expect(screen.getByRole('link', { name: 'Audit log' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Users' })).not.toBeInTheDocument();
  });

  it('signs out when the server rejects the token', async () => {
    setToken('expired');
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      json({ error: { code: 'unauthorized', message: 'Invalid or expired token', details: null, request_id: null } }, 401),
    );
    renderRoute('/admin');
    expect(await screen.findByRole('heading', { name: 'Administrator sign in' })).toBeInTheDocument();
    await waitFor(() => {
      expect(getToken()).toBeNull();
    });
  });

  it('creates a village from the form', async () => {
    setToken('tok');
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      const url = input as string;
      if (url.endsWith('/auth/me')) return Promise.resolve(json(me));
      if (url.endsWith('/admin/villages') && init?.method === 'POST') return Promise.resolve(json({}, 201));
      return Promise.resolve(json(villages));
    });
    renderRoute('/admin');
    await screen.findByRole('link', { name: 'Synthetic Admin Village' });

    await userEvent.click(screen.getByText('Add a village'));
    const fill = async (label: string, value: string) => {
      await userEvent.type(screen.getByLabelText(label), value);
    };
    await fill('Village code (e.g. UP-SRE-DEO-NAME)', 'SYNTHETIC-NEW');
    await fill('Village name', 'Synthetic New');
    await fill('State code', 'syn');
    await fill('State name', 'Synthetic');
    await fill('District code', 'SYN');
    await fill('District name', 'Synthetic District');
    await fill('Tehsil code', 'SYN');
    await fill('Tehsil name', 'Synthetic Tehsil');
    await userEvent.click(screen.getByRole('button', { name: 'Create village' }));

    expect(await screen.findByText(/Village created/)).toBeInTheDocument();
    const post = fetchSpy.mock.calls.find(([, i]) => i?.method === 'POST');
    expect(JSON.parse(post?.[1]?.body as string)).toMatchObject({
      village_code: 'SYNTHETIC-NEW',
      country: 'India',
      state: { code: 'SYN', name: 'Synthetic' },
    });
  });
});
