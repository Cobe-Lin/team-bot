/**
 * @fileoverview Test helpers: a scripted fetch and a router-wrapped render.
 */
import {render} from '@testing-library/react';
import {MemoryRouter} from 'react-router';
import {vi} from 'vitest';

import {AppRoutes} from './App';
import {AuthProvider} from './auth';

type Handler = (body: unknown, init: RequestInit) => [number, unknown?];

/**
 * Stubs `fetch` with per-route handlers keyed by `"METHOD /path"`.
 * Unknown routes answer 404.
 */
export function mockApi(routes: Record<string, Handler>) {
  const fn = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const key = `${init.method ?? 'GET'} ${String(input)}`;
    const handler = routes[key];
    const body = init.body ? JSON.parse(String(init.body)) : undefined;
    const [status, data] = handler ? handler(body, init) : [404, {detail: 'not_found'}];
    return new Response(data === undefined || status === 204 ? null : JSON.stringify(data), {status});
  });
  vi.stubGlobal('fetch', fn);
  return fn;
}

/** Renders the app routes at `path`. */
export function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider>
        <AppRoutes />
      </AuthProvider>
    </MemoryRouter>,
  );
}

export const alice = {
  id: 1,
  email: 'alice@x.com',
  display_name: 'Alice',
  is_admin: true,
  is_verified: true,
  created_at: '2026-11-07T00:00:00Z',
};

export const tokenFor = (user: typeof alice) => ({access_token: 'tok', expires_in: 1800, user});
