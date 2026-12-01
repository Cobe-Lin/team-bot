import {act, fireEvent, render, screen} from '@testing-library/react';
import {afterEach, beforeEach, expect, test, vi} from 'vitest';

import {RealtimeProvider, useRealtimeReconnect} from './realtime';

let token = 't1';
let refreshMock = vi.fn<() => Promise<string | null>>();
vi.mock('./auth', () => ({
  useAuth: () => ({
    token,
    authed: vi.fn().mockResolvedValue(undefined),
    refreshToken: () => refreshMock(),
  }),
}));

class FakeSocket {
  static OPEN = 1;
  static CONNECTING = 0;
  static all: FakeSocket[] = [];
  readyState = 0;
  url: string;
  hangOnClose = false;
  sent: string[] = [];
  onopen?: () => void;
  onclose?: (e: {code: number}) => void;
  onmessage?: (e: {data: string}) => void;
  constructor(url: string) {
    this.url = url;
    FakeSocket.all.push(this);
  }
  send(data: string) {
    this.sent.push(data);
  }
  open() {
    this.readyState = 1;
    this.onopen?.();
  }
  close(code = 1006) {
    if (this.hangOnClose) {
      // Simulate a blackholed/half-open socket in Chrome: enters CLOSING (2)
      // and waits 15-30s for TCP timeout before firing `onclose`.
      this.readyState = 2;
      return;
    }
    this.readyState = 3;
    this.onclose?.({code});
  }
}

beforeEach(() => {
  FakeSocket.all = [];
  token = 't1';
  refreshMock = vi.fn<() => Promise<string | null>>().mockResolvedValue(null);
  vi.stubGlobal('WebSocket', FakeSocket);
  vi.useFakeTimers();
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

test('a refreshed token does not drop the open socket and reconnects fast', () => {
  const view = render(<RealtimeProvider>x</RealtimeProvider>);
  act(() => FakeSocket.all[0].open());
  token = 't2';
  view.rerender(<RealtimeProvider>x</RealtimeProvider>);
  expect(FakeSocket.all).toHaveLength(1);
  expect(FakeSocket.all[0].readyState).toBe(1);
  // A healthy connection dropping retries almost immediately (200ms) with the new token.
  act(() => FakeSocket.all[0].close());
  act(() => void vi.advanceTimersByTime(200));
  expect(FakeSocket.all).toHaveLength(2);
  expect(FakeSocket.all[1].url).toContain('token=t2');
});

test('coming back online reconnects without waiting out the backoff', () => {
  render(<RealtimeProvider>x</RealtimeProvider>);
  for (let i = 0; i < 4; i++) {
    act(() => FakeSocket.all.at(-1)!.close());
    act(() => void vi.advanceTimersByTime(10_000));
  }
  const before = FakeSocket.all.length;
  act(() => FakeSocket.all.at(-1)!.close());
  act(() => void window.dispatchEvent(new Event('online')));
  expect(FakeSocket.all.length).toBe(before + 1);
});

test('a socket that stops answering pings is detached and replaced even if close() hangs', () => {
  render(<RealtimeProvider>x</RealtimeProvider>);
  FakeSocket.all[0].hangOnClose = true;
  act(() => FakeSocket.all[0].open());
  act(() => void vi.advanceTimersByTime(10_000 + 5_000));
  // Even though the old socket stays stuck in CLOSING (2) without firing onclose,
  // a fresh replacement socket opens 200ms later.
  expect(FakeSocket.all[0].readyState).toBe(2);
  act(() => void vi.advanceTimersByTime(200));
  expect(FakeSocket.all).toHaveLength(2);
  // A belated onclose from the dead socket must not affect the new socket.
  act(() => FakeSocket.all[1].open());
  act(() => FakeSocket.all[0].onclose?.({code: 1006}));
  expect(FakeSocket.all[1].readyState).toBe(1);
  expect(FakeSocket.all).toHaveLength(2);
});

test('4401 refreshes the token and reconnects immediately with the new token', async () => {
  refreshMock.mockImplementation(async () => {
    token = 't-fresh';
    return 't-fresh';
  });
  render(<RealtimeProvider>x</RealtimeProvider>);
  await act(async () => {
    FakeSocket.all[0].close(4401);
    await Promise.resolve();
  });
  act(() => void vi.advanceTimersByTime(0));
  expect(refreshMock).toHaveBeenCalledTimes(1);
  expect(FakeSocket.all).toHaveLength(2);
  expect(FakeSocket.all[1].url).toContain('token=t-fresh');
});

test('a handshake failure before open refreshes the token in the background', async () => {
  refreshMock.mockImplementation(async () => {
    token = 't-recovered';
    return 't-recovered';
  });
  render(<RealtimeProvider>x</RealtimeProvider>);
  await act(async () => {
    FakeSocket.all[0].close(1006);
    await Promise.resolve();
    await Promise.resolve();
  });
  act(() => void vi.advanceTimersByTime(0));
  expect(refreshMock).toHaveBeenCalledTimes(1);
  expect(FakeSocket.all).toHaveLength(2);
  expect(FakeSocket.all[1].url).toContain('token=t-recovered');
});

test('a stalled connecting handshake detaches and retries even if close() hangs', () => {
  render(<RealtimeProvider>x</RealtimeProvider>);
  FakeSocket.all[0].hangOnClose = true;
  act(() => void vi.advanceTimersByTime(5_000));
  expect(FakeSocket.all[0].readyState).toBe(2);
  act(() => void vi.advanceTimersByTime(500));
  expect(FakeSocket.all).toHaveLength(2);
});

test('manual reconnect immediately replaces a pending reconnect wait', () => {
  function Trigger() {
    const reconnect = useRealtimeReconnect();
    return (
      <button type="button" onClick={reconnect}>
        now
      </button>
    );
  }
  render(
    <RealtimeProvider>
      <Trigger />
    </RealtimeProvider>,
  );
  act(() => FakeSocket.all[0].close());
  expect(FakeSocket.all).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', {name: 'now'}));
  expect(FakeSocket.all).toHaveLength(2);
});
