/**
 * @fileoverview Root component. Placeholder shell until the chat UI lands.
 */
import {useEffect, useState} from 'react';

import {fetchHealth, type Health} from './api';

/** Renders the app shell and the server connection status. */
export function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetchHealth().then(setHealth, (e: Error) => setError(e.message));
  }, []);

  return (
    <main className="min-h-dvh flex items-center justify-center bg-slate-50 px-4 text-slate-900">
      <div className="text-center">
        <h1 className="text-3xl font-semibold tracking-tight">team-bot</h1>
        <p className="mt-2 text-sm text-slate-500">
          {error
            ? `服务器未连接：${error}`
            : health
              ? `服务器已连接 · v${health.version}`
              : '正在连接服务器…'}
        </p>
      </div>
    </main>
  );
}
