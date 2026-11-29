/**
 * @fileoverview Session state: in-memory access token, restored on load from
 * the HttpOnly refresh cookie and refreshed proactively before expiry.
 */
import {createContext, useCallback, useContext, useEffect, useMemo, useRef, useState} from 'react';
import type {ReactNode} from 'react';

import {ApiError, request, type RegisterResponse, type TokenResponse, type User} from './api';

/** Refresh the access token this long before it expires. */
const REFRESH_LEAD_MS = 120_000;
/** Minimum wait before a proactive background refresh. */
const MIN_REFRESH_DELAY_MS = 30_000;

/** Values exposed by {@link AuthProvider}. */
export interface AuthState {
  /** Signed-in user, `null` when signed out, `undefined` while restoring. */
  user: User | null | undefined;
  login(email: string, password: string): Promise<void>;
  register(email: string, password: string, displayName: string): Promise<RegisterResponse>;
  logout(): Promise<void>;
  /** Current access token, for WebSocket connections. */
  token: string | null;
  /** Refreshes the access token using the HttpOnly refresh cookie. */
  refreshToken(): Promise<string | null>;
  /** Calls an authenticated endpoint, refreshing the token once on 401. */
  authed<T>(path: string, options?: {method?: string; body?: unknown}): Promise<T>;
}

const AuthContext = createContext<AuthState | null>(null);

/** Provides session state to the tree. */
export function AuthProvider({children}: {children: ReactNode}) {
  const [user, setUser] = useState<User | null | undefined>(undefined);
  const [token, setToken] = useState<string | null>(null);
  const tokenRef = useRef<string | null>(null);
  tokenRef.current = token;
  const expiresAtRef = useRef<number>(0);
  const inFlightRef = useRef<Promise<string> | null>(null);
  const timerRef = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  const accept = useCallback((resp: TokenResponse) => {
    tokenRef.current = resp.access_token;
    expiresAtRef.current = resp.expires_in > 0 ? Date.now() + resp.expires_in * 1000 : 0;
    setToken(resp.access_token);
    setUser(resp.user);
    return resp.access_token;
  }, []);

  const refresh = useCallback(async () => {
    if (inFlightRef.current) return inFlightRef.current;
    const hadSession = tokenRef.current !== null;
    const p = request<TokenResponse>('/api/auth/refresh', {method: 'POST'})
      .then((resp) => accept(resp))
      .catch((e: unknown) => {
        const unauthorized = e instanceof ApiError && (e.status === 401 || e.status === 403);
        // Only clear an active session when the server explicitly rejects it;
        // transient network/5xx blips should not kick the user to login.
        if (!hadSession || unauthorized) {
          tokenRef.current = null;
          expiresAtRef.current = 0;
          setToken(null);
          setUser(null);
        }
        throw e;
      })
      .finally(() => {
        if (inFlightRef.current === p) inFlightRef.current = null;
      });
    inFlightRef.current = p;
    return p;
  }, [accept]);

  const refreshToken = useCallback(async (): Promise<string | null> => {
    try {
      return await refresh();
    } catch {
      return null;
    }
  }, [refresh]);

  useEffect(() => {
    refresh().catch(() => undefined);
  }, [refresh]);

  // Proactively rotate the access token shortly before it expires so WebSocket
  // reconnects always carry a valid token without hitting 4401 first.
  useEffect(() => {
    clearTimeout(timerRef.current);
    if (!token || !expiresAtRef.current) return;
    const delay = Math.max(MIN_REFRESH_DELAY_MS, expiresAtRef.current - Date.now() - REFRESH_LEAD_MS);
    timerRef.current = setTimeout(() => {
      refresh().catch(() => undefined);
    }, delay);
    const onVisible = () => {
      if (document.visibilityState !== 'visible') return;
      if (expiresAtRef.current && Date.now() >= expiresAtRef.current - REFRESH_LEAD_MS) {
        refresh().catch(() => undefined);
      }
    };
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      clearTimeout(timerRef.current);
      document.removeEventListener('visibilitychange', onVisible);
    };
  }, [token, refresh]);

  const value = useMemo<AuthState>(
    () => ({
      user,
      token,
      refreshToken,
      async login(email, password) {
        accept(await request<TokenResponse>('/api/auth/login', {body: {email, password}}));
      },
      register(email, password, displayName) {
        return request<RegisterResponse>('/api/auth/register', {
          body: {email, password, display_name: displayName},
        });
      },
      async logout() {
        await request('/api/auth/logout', {method: 'POST'}).catch(() => undefined);
        tokenRef.current = null;
        expiresAtRef.current = 0;
        clearTimeout(timerRef.current);
        setToken(null);
        setUser(null);
      },
      async authed<T>(path: string, options: {method?: string; body?: unknown} = {}) {
        try {
          return await request<T>(path, {...options, token: tokenRef.current});
        } catch (e) {
          if (!(e instanceof ApiError) || e.status !== 401) throw e;
          return request<T>(path, {...options, token: await refresh()});
        }
      },
    }),
    [user, token, accept, refresh, refreshToken],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

/** Returns the session state; must be used under {@link AuthProvider}. */
export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used within AuthProvider');
  return ctx;
}
