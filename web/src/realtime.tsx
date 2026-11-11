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

/** Longest wait between reconnect attempts. */
const MAX_BACKOFF_MS = 10_000;
/** Heartbeat period; a socket that misses a pong for this long is dead. */
const PING_MS = 25_000;
const PONG_TIMEOUT_MS = 10_000;

/**
 * Opens the socket for the current session and shares it with the tree.
 *
 * The socket lives as long as the user is signed in: a refreshed access token
 * is only used for the next connect, so the 30-minute refresh does not drop a
 * healthy connection. Coming back to the tab or back online reconnects at
 * once instead of waiting out the backoff, and a socket that stops answering
 * pings (e.g. after a network change) is replaced.
 */
export function RealtimeProvider({children}: {children: ReactNode}) {
  const {token, authed} = useAuth();
  const listeners = useRef(new Set<Listener>());
  const [connected, setConnected] = useState(false);
  const tokenRef = useRef(token);
  tokenRef.current = token;
  const authedRef = useRef(authed);
  authedRef.current = authed;
  const signedIn = token !== null;

  useEffect(() => {
    if (!signedIn || typeof WebSocket === 'undefined') return;
    let ws: WebSocket | null = null;
    let retry = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let ping: ReturnType<typeof setInterval> | undefined;
    let pongTimer: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;

    const schedule = (delay: number) => {
      clearTimeout(timer);
      timer = setTimeout(connect, delay);
    };

    const connect = () => {
      clearTimeout(timer);
      const current = tokenRef.current;
      if (stopped || !current) return;
      if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
      const proto = location.protocol === 'https:' ? 'wss' : 'ws';
      const sock = new WebSocket(`${proto}://${location.host}/api/ws?token=${encodeURIComponent(current)}`);
      ws = sock;
      sock.onopen = () => {
        retry = 0;
        setConnected(true);
        clearInterval(ping);
        ping = setInterval(() => {
          if (sock.readyState !== WebSocket.OPEN) return;
          sock.send('ping');
          clearTimeout(pongTimer);
          pongTimer = setTimeout(() => sock.close(), PONG_TIMEOUT_MS);
        }, PING_MS);
      };
      sock.onmessage = (msg) => {
        clearTimeout(pongTimer);
        let event: RealtimeEvent;
        try {
          event = JSON.parse(String(msg.data)) as RealtimeEvent;
        } catch {
          return;
        }
        if (event.type === 'pong') return;
        listeners.current.forEach((fn) => fn(event));
      };
      sock.onclose = (e) => {
        if (ws !== sock) return;
        ws = null;
        setConnected(false);
        clearInterval(ping);
        clearTimeout(pongTimer);
        if (stopped) return;
        if (e.code === 4401) {
          // Token expired: refresh it, then reconnect with the new one.
          authedRef.current('/api/auth/me')
            .catch(() => undefined)
            .finally(() => schedule(0));
          return;
        }
        schedule(Math.min(MAX_BACKOFF_MS, 1000 * 2 ** retry++));
      };
    };

    const wake = () => {
      if (document.visibilityState === 'hidden') return;
      if (ws?.readyState === WebSocket.OPEN) {
        // A socket that survived sleep may be half-open; a ping finds out.
        ws.send('ping');
        clearTimeout(pongTimer);
        const sock = ws;
        pongTimer = setTimeout(() => sock.close(), PONG_TIMEOUT_MS);
        return;
      }
      retry = 0;
      connect();
    };

    connect();
    document.addEventListener('visibilitychange', wake);
    window.addEventListener('online', wake);
    return () => {
      stopped = true;
      document.removeEventListener('visibilitychange', wake);
      window.removeEventListener('online', wake);
      clearTimeout(timer);
      clearInterval(ping);
      clearTimeout(pongTimer);
      ws?.close();
    };
  }, [signedIn]);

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
