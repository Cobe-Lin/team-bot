import {act, render} from '@testing-library/react';
import {afterEach, beforeEach, expect, test, vi} from 'vitest';

import {RealtimeProvider} from './realtime';

let token = 't1';
vi.mock('./auth', () => ({useAuth: () => ({token, authed: vi.fn().mockResolvedValue(undefined)})}));

class FakeSocket {
  static OPEN = 1;
  static CONNECTING = 0;
  static all: FakeSocket[] = [];
  readyState = 0;
  url: string;
  onopen?: () => void;
  onclose?: (e: {code: number}) => void;
  onmessage?: (e: {data: string}) => void;
  constructor(url: string) {
    this.url = url;
    FakeSocket.all.push(this);
  }
  send() {}
  open() {
    this.readyState = 1;
    this.onopen?.();
  }
  close(code = 1006) {
    this.readyState = 3;
    this.onclose?.({code});
  }
}

beforeEach(() => {
  FakeSocket.all = [];
  token = 't1';
  vi.stubGlobal('WebSocket', FakeSocket);
  vi.useFakeTimers();
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

test('a refreshed token does not drop the open socket', () => {
  const view = render(<RealtimeProvider>x</RealtimeProvider>);
  act(() => FakeSocket.all[0].open());
  token = 't2';
  view.rerender(<RealtimeProvider>x</RealtimeProvider>);
  expect(FakeSocket.all).toHaveLength(1);
  expect(FakeSocket.all[0].readyState).toBe(1);
  // The next connect uses the new token.
  act(() => FakeSocket.all[0].close());
  act(() => void vi.advanceTimersByTime(1000));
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

test('a socket that stops answering pings is replaced', () => {
  render(<RealtimeProvider>x</RealtimeProvider>);
  act(() => FakeSocket.all[0].open());
  act(() => void vi.advanceTimersByTime(25_000 + 10_000));
  expect(FakeSocket.all[0].readyState).toBe(3);
  act(() => void vi.advanceTimersByTime(1000));
  expect(FakeSocket.all).toHaveLength(2);
});
