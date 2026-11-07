/**
 * @fileoverview Root component: routes and the signed-in shell.
 */
import {useEffect, useState} from 'react';
import {BrowserRouter, Link, Navigate, Outlet, Route, Routes, useLocation} from 'react-router';

import {fetchHealth, type Health} from './api';
import {AuthProvider, useAuth} from './auth';
import {AdminUsersPage} from './pages/AdminUsersPage';
import {LoginPage} from './pages/LoginPage';
import {RegisterPage} from './pages/RegisterPage';
import {VerifyEmailPage} from './pages/VerifyEmailPage';

/** Redirects to `/login` unless signed in; blank while the session restores. */
function RequireAuth({admin = false}: {admin?: boolean}) {
  const {user} = useAuth();
  const location = useLocation();
  if (user === undefined) return null;
  if (user === null) return <Navigate to="/login" replace state={{from: location.pathname}} />;
  if (admin && !user.is_admin) return <Navigate to="/" replace />;
  return <Outlet />;
}

/** Top bar and content area for signed-in pages. */
function Shell() {
  const {user, logout} = useAuth();
  return (
    <div className="min-h-dvh bg-slate-50 text-slate-900">
      <header className="flex items-center justify-between border-b border-slate-200 bg-white px-4 py-3">
        <Link to="/" className="font-semibold text-indigo-600">team-bot</Link>
        <nav className="flex items-center gap-4 text-sm">
          {user?.is_admin && <Link to="/admin/users" className="text-slate-600 hover:text-slate-900">用户管理</Link>}
          <span className="hidden text-slate-500 sm:inline">{user?.display_name}</span>
          <button onClick={logout} className="text-slate-600 hover:text-slate-900">退出</button>
        </nav>
      </header>
      <main className="mx-auto max-w-3xl px-4 py-6">
        <Outlet />
      </main>
    </div>
  );
}

/** Placeholder home until chats land. */
function Home() {
  const {user} = useAuth();
  const [health, setHealth] = useState<Health | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetchHealth().then(setHealth, (e: Error) => setError(e.message));
  }, []);

  return (
    <div>
      <h1 className="text-2xl font-semibold">你好，{user?.display_name}</h1>
      <p className="mt-2 text-sm text-slate-500">
        {error ? `服务器未连接：${error}` : health ? `服务器已连接 · v${health.version}` : '正在连接服务器…'}
      </p>
    </div>
  );
}

/** Application routes. */
export function AppRoutes() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/register" element={<RegisterPage />} />
      <Route path="/verify-email" element={<VerifyEmailPage />} />
      <Route element={<RequireAuth />}>
        <Route element={<Shell />}>
          <Route index element={<Home />} />
          <Route element={<RequireAuth admin />}>
            <Route path="/admin/users" element={<AdminUsersPage />} />
          </Route>
        </Route>
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}

/** Root component with router and session providers. */
export function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <AppRoutes />
      </AuthProvider>
    </BrowserRouter>
  );
}
