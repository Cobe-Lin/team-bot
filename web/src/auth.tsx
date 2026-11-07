/**
 * @fileoverview Session state: in-memory access token, restored on load from
 * the HttpOnly refresh cookie.
 */
import {createContext, useCallback, useContext, useEffect, useMemo, useState} from 'react';
import type {ReactNode} from 'react';

import {ApiError, request, type RegisterResponse, type TokenResponse, type User} from './api';

/** Values exposed by {@link AuthProvider}. */
export interface AuthState {
  /** Signed-in user, `null` when signed out, `undefined` while restoring. */
  user: User | null | undefined;
  login(email: string, password: string): Promise<void>;
  register(email: string, password: string, displayName: string): Promise<RegisterResponse>;
  logout(): Promise<void>;
  /** Current access token, for WebSocket connections. */
  token: string | null;
  /** Calls an authenticated endpoint, refreshing the token once on 401. */
  authed<T>(path: string, options?: {method?: string; body?: unknown}): Promise<T>;
}

const AuthContext = createContext<AuthState | null>(null);

/** Provides session state to the tree. */
export function AuthProvider({children}: {children: ReactNode}) {
  const [user, setUser] = useState<User | null | undefined>(undefined);
  const [token, setToken] = useState<string | null>(null);

  const accept = useCallback((resp: TokenResponse) => {
    setToken(resp.access_token);
    setUser(resp.user);
    return resp.access_token;
  }, []);

  const refresh = useCallback(async () => {
    try {
      return accept(await request<TokenResponse>('/api/auth/refresh', {method: 'POST'}));
    } catch (e) {
      setToken(null);
      setUser(null);
      throw e;
    }
  }, [accept]);

  useEffect(() => {
    refresh().catch(() => undefined);
  }, [refresh]);

  const value = useMemo<AuthState>(
    () => ({
      user,
      token,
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
        setToken(null);
        setUser(null);
      },
      async authed<T>(path: string, options: {method?: string; body?: unknown} = {}) {
        try {
          return await request<T>(path, {...options, token});
        } catch (e) {
          if (!(e instanceof ApiError) || e.status !== 401) throw e;
          return request<T>(path, {...options, token: await refresh()});
        }
      },
    }),
    [user, token, accept, refresh],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

/** Returns the session state; must be used under {@link AuthProvider}. */
export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used within AuthProvider');
  return ctx;
}
