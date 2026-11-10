/**
 * @fileoverview Data-fetching hook built on the authenticated client.
 */
import {useCallback, useEffect, useState} from 'react';

import {useAuth} from './auth';

/** Result of {@link useApi}. */
export interface Resource<T> {
  data: T | undefined;
  error: string | null;
  reload(): void;
  setData(v: T): void;
}

/**
 * Loads `path` with the session token and re-loads when it changes.
 * @param path API path, or `null` to skip loading.
 */
export function useApi<T>(path: string | null): Resource<T> {
  const {authed} = useAuth();
  const [data, setData] = useState<T | undefined>(undefined);
  const [error, setError] = useState<string | null>(null);
  const [nonce, setNonce] = useState(0);

  useEffect(() => {
    if (path === null) return;
    let live = true;
    authed<T>(path).then(
      (d) => live && (setData(d), setError(null)),
      (e: Error) => live && setError(e.message),
    );
    return () => {
      live = false;
    };
    // `authed` changes identity on token refresh; reloading then is unnecessary.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, nonce]);

  const reload = useCallback(() => setNonce((n) => n + 1), []);
  return {data, error, reload, setData};
}
