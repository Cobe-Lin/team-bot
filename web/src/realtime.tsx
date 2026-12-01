/**
 * @fileoverview One WebSocket per signed-in tab, fanned out to subscribers.
 * Reconnects quickly with backoff, detaches half-open/stalled sockets without
 * waiting on browser TCP close timeouts, and re-authenticates when the token expires.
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
  reconnect(): void;
}

const RealtimeContext = createContext<RealtimeState | null>(null);

/** Fast retry right after a healthy connection drops (proxy reset, blip). */
const FIRST_RETRY_MS = 200;
/** Base backoff when consecutive handshakes fail. */
const BASE_RETRY_MS = 500;
/** Longest wait between reconnect attempts. */
const MAX_BACKOFF_MS = 10_000;
/** Heartbeat period; keeps NAT/proxies warm and catches half-open sockets quickly. */
const PING_MS = 10_000;
/** How long to wait for a pong (or any message) before replacing the socket. */
const PONG_TIMEOUT_MS = 5_000;
/** How long a CONNECTING handshake may stall before we detach and retry. */
const CONNECT_TIMEOUT_MS = 5_000;
/** Minimum spacing between background token refreshes on handshake failures. */
const AUTH_REFRESH_COOLDOWN_MS = 10_000;
/** Skip redundant wake-up pings when traffic arrived within this window. */
const RECENT_TRAFFIC_MS = 3_000;

/**
 * Opens the socket for the current session and shares it with the tree.
 *
 * The socket lives as long as the user is signed in: a refreshed access token
 * is only used for the next connect, so token rotation does not drop a healthy
 * connection. Coming back to the tab or back online reconnects at once instead
 * of waiting out the backoff, and a socket that stalls during handshake or
 * stops answering pings (e.g. after a proxy reset or network switch) is
 * detached and replaced immediately rather than waiting for the browser's
 * CLOSING -> CLOSED TCP timeout.
 */
export function RealtimeProvider({children}: {children: ReactNode}) {
  const {token, authed, refreshToken} = useAuth();
  const listeners = useRef(new Set<Listener>());
  const [connected, setConnected] = useState(false);
  const tokenRef = useRef(token);
  tokenRef.current = token;
  const authedRef = useRef(authed);
  authedRef.current = authed;
  const refreshRef = useRef(refreshToken);
  refreshRef.current = refreshToken;
  const reconnectRef = useRef<() => void>(() => undefined);
  const signedIn = token !== null;

  useEffect(() => {
    if (!signedIn || typeof WebSocket === 'undefined') return;
    let ws: WebSocket | null = null;
    let retry = 0;
    let authRetries = 0;
    let lastAuthRefreshAt = 0;
    let lastRecvAt = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let ping: ReturnType<typeof setInterval> | undefined;
    let pongTimer: ReturnType<typeof setTimeout> | undefined;
    let connectTimer: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;

    const clearSocketTimers = () => {
      clearTimeout(connectTimer);
      connectTimer = undefined;
      clearInterval(ping);
      ping = undefined;
      clearTimeout(pongTimer);
      pongTimer = undefined;
    };

    const schedule = (delay: number) => {
      clearTimeout(timer);
      timer = setTimeout(connect, delay);
    };

    const refreshAccessToken = async (): Promise<string | null> => {
      lastAuthRefreshAt = Date.now();
      if (refreshRef.current) {
        const next = await refreshRef.current().catch(() => null);
        if (next) tokenRef.current = next;
        return next;
      }
      await authedRef.current('/api/auth/me').catch(() => undefined);
      return tokenRef.current;
    };

    const handleDisconnect = (opened: boolean, staleToken: string, code: number) => {
      if (stopped) return;
      if (code === 4401) {
        // Token expired: refresh it, then reconnect with bounded backoff if refresh keeps failing.
        const delay = authRetries === 0 ? 0 : Math.min(MAX_BACKOFF_MS, 1000 * 2 ** (authRetries - 1));
        authRetries += 1;
        refreshAccessToken().finally(() => {
          if (!stopped) schedule(delay);
        });
        return;
      }
      // If the handshake failed before opening (e.g. a proxy turned an auth
      // rejection into 1006), refresh the token in the background so the next
      // retry carries a fresh token instead of looping with an expired one.
      if (!opened && Date.now() - lastAuthRefreshAt >= AUTH_REFRESH_COOLDOWN_MS) {
        void refreshAccessToken().then((next) => {
          if (!stopped && next && next !== staleToken && ws === null) {
            retry = 0;
            schedule(0);
          }
        });
      }
      const delay = opened ? FIRST_RETRY_MS : Math.min(MAX_BACKOFF_MS, BASE_RETRY_MS * 2 ** retry++);
      if (opened) retry = 0;
      schedule(delay);
    };

    // Detach immediately before calling `sock.close()`: on half-open/blackholed
    // TCP sockets, browsers transition to CLOSING and can wait 15-30s before
    // firing `onclose`. Detaching lets a fresh socket open in 200ms.
    const abortSocket = (sock: WebSocket, opened: boolean, usedToken: string) => {
      if (ws !== sock) return;
      ws = null;
      clearSocketTimers();
      setConnected(false);
      try {
        sock.close();
      } catch {
        // ignore
      }
      handleDisconnect(opened, usedToken, 1006);
    };

    const sendPing = (sock: WebSocket, usedToken: string) => {
      if (ws !== sock || sock.readyState !== WebSocket.OPEN) return;
      if (pongTimer !== undefined) return;
      // Avoid false-positive pong timeouts when Chromium throttles timers in hidden tabs.
      if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return;
      try {
        sock.send('ping');
      } catch {
        abortSocket(sock, true, usedToken);
        return;
      }
      pongTimer = setTimeout(() => {
        pongTimer = undefined;
        abortSocket(sock, true, usedToken);
      }, PONG_TIMEOUT_MS);
    };

    const connect = () => {
      clearTimeout(timer);
      const current = tokenRef.current;
      if (stopped || !current) return;
      if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
      const proto = location.protocol === 'https:' ? 'wss' : 'ws';
      const sock = new WebSocket(`${proto}://${location.host}/api/ws?token=${encodeURIComponent(current)}`);
      let opened = false;
      ws = sock;
      clearSocketTimers();
      connectTimer = setTimeout(() => {
        connectTimer = undefined;
        if (!opened) abortSocket(sock, false, current);
      }, CONNECT_TIMEOUT_MS);
      sock.onopen = () => {
        if (ws !== sock) return;
        opened = true;
        lastRecvAt = Date.now();
        clearTimeout(connectTimer);
        connectTimer = undefined;
        retry = 0;
        authRetries = 0;
        setConnected(true);
        clearInterval(ping);
        ping = setInterval(() => sendPing(sock, current), PING_MS);
      };
      sock.onmessage = (msg) => {
        if (ws !== sock) return;
        lastRecvAt = Date.now();
        if (pongTimer !== undefined) {
          clearTimeout(pongTimer);
          pongTimer = undefined;
        }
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
        clearSocketTimers();
        setConnected(false);
        handleDisconnect(opened, current, e.code);
      };
    };

    const forceReconnect = () => {
      if (stopped) return;
      retry = 0;
      authRetries = 0;
      if (ws) {
        const old = ws;
        ws = null;
        clearSocketTimers();
        setConnected(false);
        try {
          old.close();
        } catch {
          // ignore
        }
      }
      connect();
    };
    reconnectRef.current = forceReconnect;

    const wake = () => {
      if (document.visibilityState === 'hidden') return;
      if (ws?.readyState === WebSocket.OPEN) {
        if (Date.now() - lastRecvAt >= RECENT_TRAFFIC_MS) {
          // A socket that survived sleep may be half-open; a single ping checks fast.
          sendPing(ws, tokenRef.current ?? '');
        }
        return;
      }
      retry = 0;
      connect();
    };

    const onOnline = () => {
      if (ws?.readyState === WebSocket.OPEN) {
        sendPing(ws, tokenRef.current ?? '');
        return;
      }
      retry = 0;
      connect();
    };

    connect();
    document.addEventListener('visibilitychange', wake);
    window.addEventListener('online', onOnline);
    return () => {
      stopped = true;
      reconnectRef.current = () => undefined;
      document.removeEventListener('visibilitychange', wake);
      window.removeEventListener('online', onOnline);
      clearTimeout(timer);
      clearSocketTimers();
      ws?.close();
    };
  }, [signedIn]);

  const subscribe = useCallback((fn: Listener) => {
    listeners.current.add(fn);
    return () => void listeners.current.delete(fn);
  }, []);
  const reconnect = useCallback(() => reconnectRef.current(), []);
  const value = useMemo(() => ({connected, subscribe, reconnect}), [connected, subscribe, reconnect]);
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

/** Returns a function that forces an immediate WebSocket reconnect. */
export function useRealtimeReconnect(): () => void {
  const ctx = useContext(RealtimeContext);
  return ctx?.reconnect ?? (() => undefined);
}
