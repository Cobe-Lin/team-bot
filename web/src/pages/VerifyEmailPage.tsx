/**
 * @fileoverview Landing page for emailed verification links.
 */
import {useEffect, useRef, useState} from 'react';
import {Link, useSearchParams} from 'react-router';

import {request} from '../api';
import {Alert, AuthCard} from '../components/AuthCard';

/** Consumes `?token=` once and reports the outcome. */
export function VerifyEmailPage() {
  const [params] = useSearchParams();
  const token = params.get('token');
  const [state, setState] = useState<'pending' | 'ok' | string>(token ? 'pending' : '链接缺少验证参数');
  const started = useRef(false);

  useEffect(() => {
    if (!token || started.current) return;
    started.current = true; // StrictMode double-invokes effects; tokens are single-use.
    request('/api/auth/verify', {body: {token}}).then(
      () => setState('ok'),
      (e: Error) => setState(e.message),
    );
  }, [token]);

  return (
    <AuthCard title="邮箱验证">
      {state === 'pending' && <p className="text-sm text-slate-500">正在验证…</p>}
      {state === 'ok' && <Alert tone="info">验证成功，现在可以登录了。</Alert>}
      {state !== 'pending' && state !== 'ok' && <Alert tone="error">{state}</Alert>}
      <Link to="/login" className="block text-center text-sm font-medium text-indigo-600">
        前往登录
      </Link>
    </AuthCard>
  );
}
