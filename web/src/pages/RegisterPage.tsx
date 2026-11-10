/**
 * @fileoverview Account registration.
 */
import {useState} from 'react';
import type {FormEvent} from 'react';
import {Link, useNavigate} from 'react-router';

import {useAuth} from '../auth';
import {Alert, AuthCard, Field, SubmitButton} from '../components/AuthCard';

/** Registration form. The first account is signed in directly as admin. */
export function RegisterPage() {
  const {register, login} = useAuth();
  const navigate = useNavigate();
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [sentTo, setSentTo] = useState<string | null>(null);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (password.length < 8) {
      setError('密码至少 8 位');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const resp = await register(email, password, name);
      if (resp.verification_required) {
        setSentTo(resp.user.email);
      } else {
        await login(email, password);
        navigate('/', {replace: true});
      }
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (sentTo) {
    return (
      <AuthCard title="请验证邮箱">
        <p className="text-sm leading-6 text-slate-600">
          验证邮件已发送到 <strong className="text-slate-900">{sentTo}</strong>
          ，请在 24 小时内点击邮件中的链接。若实例未配置邮件服务，请联系管理员在后台为你通过验证。
        </p>
        <Link to="/login" className="mt-5 block text-center text-sm font-medium text-indigo-600">
          返回登录
        </Link>
      </AuthCard>
    );
  }

  return (
    <AuthCard title="注册">
      <form onSubmit={onSubmit} noValidate>
        <Alert tone="error">{error}</Alert>
        <Field label="昵称" autoComplete="nickname" required maxLength={64} value={name}
          onChange={(e) => setName(e.target.value)} />
        <Field label="邮箱" type="email" autoComplete="email" required value={email}
          onChange={(e) => setEmail(e.target.value)} />
        <Field label="密码（至少 8 位）" type="password" autoComplete="new-password" required
          minLength={8} value={password} onChange={(e) => setPassword(e.target.value)} />
        <SubmitButton busy={busy}>注册</SubmitButton>
      </form>
      <p className="mt-5 text-center text-sm text-slate-500">
        已有账号？<Link to="/login" className="font-medium text-indigo-600">登录</Link>
      </p>
    </AuthCard>
  );
}
