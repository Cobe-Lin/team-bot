/**
 * @fileoverview One WebSocket per signed-in tab, fanned out to subscribers.
 * Reconnects with backoff and re-authenticates when the token expires.
 */
import {createContext, useCallback, useContext, useEffect, useMemo, useRef, useState} from 'react';
import type {ReactNode} from 'react';

import {useAuth} from './auth';

/** A server-pushed event; `type` selects the payload shape. */
export interface RealtimeEvent {
  type: string;
  [key: string]: unknown;
}

type Listener = (event: RealtimeEvent) => void;

interface RealtimeState {
  connected: boolean;
  subscribe(fn: Listener): () => void;
}

const RealtimeContext = createContext<RealtimeState | null>(null);

/** Opens the socket for the current session and shares it with the tree. */
export function RealtimeProvider({children}: {children: ReactNode}) {
  const {token, authed} = useAuth();
  const listeners = useRef(new Set<Listener>());
  const [connected, setConnected] = useState(false);

  useEffect(() => {
    if (!token || typeof WebSocket === 'undefined') return;
    let ws: WebSocket | null = null;
    let retry = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let ping: ReturnType<typeof setInterval> | undefined;
    let stopped = false;

    const connect = () => {
      const proto = location.protocol === 'https:' ? 'wss' : 'ws';
      ws = new WebSocket(`${proto}://${location.host}/api/ws?token=${encodeURIComponent(token)}`);
      ws.onopen = () => {
        retry = 0;
        setConnected(true);
        ping = setInterval(() => ws?.readyState === WebSocket.OPEN && ws.send('ping'), 25_000);
      };
      ws.onmessage = (msg) => {
        let event: RealtimeEvent;
        try {
          event = JSON.parse(String(msg.data)) as RealtimeEvent;
        } catch {
          return;
        }
        listeners.current.forEach((fn) => fn(event));
      };
      ws.onclose = (e) => {
        setConnected(false);
        clearInterval(ping);
        if (stopped) return;
        if (e.code === 4401) {
          // Token expired: an authed call refreshes it, which re-runs this effect.
          authed('/api/auth/me').catch(() => undefined);
          return;
        }
        timer = setTimeout(connect, Math.min(30_000, 1000 * 2 ** retry++));
      };
    };
    connect();
    return () => {
      stopped = true;
      clearTimeout(timer);
      clearInterval(ping);
      ws?.close();
    };
    // `authed` changes with the token, which already re-runs the effect.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token]);

  const subscribe = useCallback((fn: Listener) => {
    listeners.current.add(fn);
    return () => void listeners.current.delete(fn);
  }, []);
  const value = useMemo(() => ({connected, subscribe}), [connected, subscribe]);
  return <RealtimeContext.Provider value={value}>{children}</RealtimeContext.Provider>;
}

/**
 * Calls `handler` for every realtime event while mounted.
 * @param handler Latest handler; it may close over fresh state.
 */
export function useRealtime(handler: Listener): boolean {
  const ctx = useContext(RealtimeContext);
  const ref = useRef(handler);
  ref.current = handler;
  const subscribe = ctx?.subscribe;
  useEffect(() => subscribe?.((e) => ref.current(e)), [subscribe]);
  return ctx?.connected ?? false;
}
