/**
 * @fileoverview Admin view of accounts with manual email verification.
 */
import {useCallback, useEffect, useState} from 'react';

import type {User} from '../api';
import {useAuth} from '../auth';
import {Alert} from '../components/AuthCard';

/** Lists users; pending ones get a "verify" action. */
export function AdminUsersPage() {
  const {authed} = useAuth();
  const [users, setUsers] = useState<User[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    authed<User[]>('/api/admin/users').then(setUsers, (e: Error) => setError(e.message));
  }, [authed]);

  useEffect(load, [load]);

  async function verify(id: number) {
    try {
      await authed(`/api/admin/users/${id}/verify`, {method: 'POST'});
      load();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  return (
    <section>
      <h2 className="mb-4 text-lg font-semibold">用户管理</h2>
      <Alert tone="error">{error}</Alert>
      {users === null ? (
        <p className="text-sm text-slate-500">加载中…</p>
      ) : (
        <ul className="divide-y divide-slate-200 rounded-xl border border-slate-200 bg-white">
          {users.map((u) => (
            <li key={u.id} className="flex items-center justify-between gap-3 px-4 py-3">
              <div className="min-w-0">
                <p className="truncate font-medium">
                  {u.display_name}
                  {u.is_admin && (
                    <span className="ml-2 rounded bg-indigo-50 px-1.5 py-0.5 text-xs text-indigo-700">
                      管理员
                    </span>
                  )}
                </p>
                <p className="truncate text-sm text-slate-500">{u.email}</p>
              </div>
              {u.is_verified ? (
                <span className="shrink-0 text-sm text-emerald-700">已验证</span>
              ) : (
                <button
                  onClick={() => verify(u.id)}
                  className="shrink-0 rounded-lg border border-indigo-200 px-3 py-1.5 text-sm font-medium text-indigo-700 hover:bg-indigo-50"
                >
                  通过验证
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
