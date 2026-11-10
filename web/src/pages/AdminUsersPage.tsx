/**
 * @fileoverview Admin view of accounts: create, delete and manually verify.
 */
import {useState} from 'react';
import type {FormEvent} from 'react';

import type {User} from '../api';
import {useAuth} from '../auth';
import {Badge, Button, Card, Loading, Modal, Notice, PageHeader, TextInput, Toggle} from '../components/ui';
import {useApi} from '../hooks';

/** Lists users; admins can add accounts, verify pending ones and delete others. */
export function AdminUsersPage() {
  const {user: me, authed} = useAuth();
  const users = useApi<User[]>('/api/admin/users');
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function act(fn: () => Promise<unknown>) {
    setError(null);
    try {
      await fn();
      users.reload();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  function remove(u: User) {
    if (!confirm(`删除用户「${u.display_name}」（${u.email}）？\n其 bot、规范、项目、环境变量和私聊会一并删除，且无法恢复。`)) return;
    void act(() => authed(`/api/admin/users/${u.id}`, {method: 'DELETE'}));
  }

  return (
    <section>
      <PageHeader
        title="用户管理"
        subtitle="直接创建的账号无需邮箱验证即可登录。"
        actions={
          <Button variant="primary" onClick={() => setCreating(true)}>
            新建用户
          </Button>
        }
      />
      <Notice tone="error">{error ?? users.error}</Notice>
      {users.data === undefined ? (
        <Loading />
      ) : (
        <Card>
          <ul className="divide-y divide-slate-200">
            {users.data.map((u) => (
              <li key={u.id} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
                <div className="min-w-0 flex-1">
                  <p className="flex items-center gap-2 font-medium">
                    <span className="truncate">{u.display_name}</span>
                    {u.is_admin && <Badge tone="indigo">管理员</Badge>}
                    {u.id === me?.id && <Badge>我</Badge>}
                  </p>
                  <p className="truncate text-sm text-slate-500">{u.email}</p>
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  {u.is_verified ? (
                    <span className="text-sm text-emerald-700">已验证</span>
                  ) : (
                    <Button size="sm" onClick={() => void act(() => authed(`/api/admin/users/${u.id}/verify`, {method: 'POST'}))}>
                      通过验证
                    </Button>
                  )}
                  {u.id !== me?.id && (
                    <Button size="sm" variant="danger" onClick={() => remove(u)}>
                      删除
                    </Button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        </Card>
      )}
      {creating && (
        <CreateUserModal
          onClose={() => setCreating(false)}
          onCreated={() => {
            setCreating(false);
            users.reload();
          }}
        />
      )}
    </section>
  );
}

/** Form for a new, pre-verified account. */
function CreateUserModal({onClose, onCreated}: {onClose(): void; onCreated(): void}) {
  const {authed} = useAuth();
  const [form, setForm] = useState({email: '', display_name: '', password: '', is_admin: false});
  const [error, setError] = useState<string | null>(null);
  const set = (k: 'email' | 'display_name' | 'password') => (e: {target: {value: string}}) => setForm({...form, [k]: e.target.value});

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      await authed('/api/admin/users', {body: form});
      onCreated();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  return (
    <Modal open title="新建用户" onClose={onClose}>
      <form onSubmit={submit}>
        <Notice tone="error">{error}</Notice>
        <TextInput label="邮箱" type="email" required autoComplete="off" value={form.email} onChange={set('email')} />
        <TextInput label="显示名称" required maxLength={64} value={form.display_name} onChange={set('display_name')} />
        <TextInput
          label="初始密码"
          type="password"
          required
          minLength={8}
          maxLength={128}
          autoComplete="new-password"
          hint="至少 8 位，请线下告知对方。"
          value={form.password}
          onChange={set('password')}
        />
        <Toggle label="设为管理员" checked={form.is_admin} onChange={(v) => setForm({...form, is_admin: v})} />
        <div className="flex justify-end gap-2">
          <Button onClick={onClose}>取消</Button>
          <Button type="submit" variant="primary">
            创建
          </Button>
        </div>
      </form>
    </Modal>
  );
}
