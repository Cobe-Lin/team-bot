/**
 * @fileoverview Email + password sign-in.
 */
import {useState} from 'react';
import type {FormEvent} from 'react';
import {Link, Navigate, useLocation} from 'react-router';

import {ApiError, request} from '../api';
import {useAuth} from '../auth';
import {Alert, AuthCard, Field, SubmitButton} from '../components/AuthCard';

/** Sign-in form; offers to resend the verification email when needed. */
export function LoginPage() {
  const {user, login} = useAuth();
  const location = useLocation();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | Error | null>(null);
  const [info, setInfo] = useState<string | null>(null);

  if (user) {
    const from = (location.state as {from?: string} | null)?.from ?? '/';
    return <Navigate to={from} replace />;
  }

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setInfo(null);
    try {
      await login(email, password);
    } catch (err) {
      setError(err as Error);
    } finally {
      setBusy(false);
    }
  }

  async function resend() {
    await request('/api/auth/resend-verification', {body: {email}});
    setError(null);
    setInfo('如果该邮箱待验证，新的验证邮件已发出（1 分钟内只发一次）。');
  }

  const unverified = error instanceof ApiError && error.code === 'email_not_verified';

  return (
    <AuthCard title="登录">
      <form onSubmit={onSubmit} noValidate>
        {error && (
          <Alert tone="error">
            {error.message}
            {unverified && (
              <button type="button" onClick={resend} className="ml-2 cursor-pointer font-medium underline">
                重新发送
              </button>
            )}
          </Alert>
        )}
        <Alert tone="info">{info}</Alert>
        <Field label="邮箱" type="email" autoComplete="email" required value={email}
          onChange={(e) => setEmail(e.target.value)} />
        <Field label="密码" type="password" autoComplete="current-password" required value={password}
          onChange={(e) => setPassword(e.target.value)} />
        <SubmitButton busy={busy}>登录</SubmitButton>
      </form>
      <p className="mt-5 text-center text-sm text-slate-500">
        还没有账号？<Link to="/register" className="font-medium text-indigo-600">注册</Link>
      </p>
    </AuthCard>
  );
}
