import {render, screen} from '@testing-library/react';
import {afterEach, expect, test, vi} from 'vitest';

import {App} from './App';

afterEach(() => vi.unstubAllGlobals());

test('shows server version once health check succeeds', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response(JSON.stringify({status: 'ok', version: '9.9.9'}))),
  );
  render(<App />);
  expect(await screen.findByText(/v9\.9\.9/)).toBeInTheDocument();
});

test('shows error when server is unreachable', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response('', {status: 503})));
  render(<App />);
  expect(await screen.findByText(/服务器未连接/)).toBeInTheDocument();
});
