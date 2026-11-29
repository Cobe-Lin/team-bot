/**
 * @fileoverview Root component: routes and the signed-in shell.
 */
import {useEffect, useState} from 'react';
import {BrowserRouter, Navigate, Outlet, Route, Routes, useLocation} from 'react-router';

import {fetchHealth, type Health} from './api';
import {AuthProvider, useAuth} from './auth';
import {AuditPage} from './components/Approvals';
import {Shell} from './components/Shell';
import {AdminSettingsPage} from './pages/AdminSettingsPage';
import {AdminUsagePage} from './pages/AdminUsagePage';
import {AdminUsersPage} from './pages/AdminUsersPage';
import {BotEditorPage} from './pages/BotEditorPage';
import {BotsPage} from './pages/BotsPage';
import {CalendarPage} from './pages/CalendarPage';
import {EnvVarsPage} from './pages/EnvVarsPage';
import {ExtensionDetailPage} from './pages/ExtensionDetailPage';
import {ExtensionsPage} from './pages/ExtensionsPage';
import {ChatsRoute} from './pages/GroupChat';
import {LoginPage} from './pages/LoginPage';
import {ModelsPage} from './pages/ModelsPage';
import {ProjectsPage} from './pages/ProjectsPage';
import {RegisterPage} from './pages/RegisterPage';
import {SharePage} from './pages/SharePage';
import {SkillJobPage} from './pages/SkillJobPage';
import {VerifyEmailPage} from './pages/VerifyEmailPage';

/** Redirects to `/login` unless signed in; blank while the session restores. */
function RequireAuth({admin = false}: {admin?: boolean}) {
  const {user} = useAuth();
  const location = useLocation();
  if (user === undefined) return null;
  if (user === null) return <Navigate to="/login" replace state={{from: location.pathname + location.search + location.hash}} />;
  if (admin && !user.is_admin) return <Navigate to="/" replace />;
  return <Outlet />;
}

/** Server status page. */
function Home() {
  const {user} = useAuth();
  const [health, setHealth] = useState<Health | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetchHealth().then(setHealth, (e: Error) => setError(e.message));
  }, []);

  return (
    <div>
      <h1 className="text-xl font-semibold">你好，{user?.display_name}</h1>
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
      <Route path="/s/:token" element={<SharePage />} />
      <Route element={<RequireAuth />}>
        <Route element={<Shell />}>
          <Route index element={<Navigate to="/chats" replace />} />
          <Route path="/chats" element={<ChatsRoute />} />
          <Route path="/chats/:id" element={<ChatsRoute />} />
          <Route path="/calendar" element={<CalendarPage />} />
          <Route path="/projects" element={<ProjectsPage />} />
          <Route path="/schedules" element={<Navigate to="/bots" replace />} />
          <Route path="/status" element={<Home />} />
          <Route path="/bots" element={<BotsPage />} />
          <Route path="/bots/new" element={<BotEditorPage />} />
          <Route path="/bots/:id" element={<BotEditorPage key="edit" />} />
          <Route path="/skills" element={<ExtensionsPage />} />
          <Route path="/skills/jobs/:id" element={<SkillJobPage />} />
          <Route path="/skills/:id" element={<ExtensionDetailPage />} />
          <Route path="/specs" element={<Navigate to="/skills" replace />} />
          <Route path="/env" element={<EnvVarsPage />} />
          <Route path="/models" element={<ModelsPage />} />
          <Route path="/accounts" element={<Navigate to="/models" replace />} />
          <Route element={<RequireAuth admin />}>
            <Route path="/admin/usage" element={<AdminUsagePage />} />
            <Route path="/admin/users" element={<AdminUsersPage />} />
            <Route path="/admin/settings" element={<AdminSettingsPage />} />
            <Route path="/admin/audit" element={<AuditPage />} />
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
