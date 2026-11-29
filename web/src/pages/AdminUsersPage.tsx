/**
 * @fileoverview Admin view of accounts: create, delete and manually verify.
 */
import {useMemo, useState} from 'react';
import type {FormEvent} from 'react';
import {Link} from 'react-router';

import type {User} from '../api';
import {useAuth} from '../auth';
import {Icon} from '../components/icons';
import {Badge, Button, Card, EmptyState, Loading, Modal, Notice, PageHeader, SearchField, TextInput, Toggle} from '../components/ui';
import {useApi} from '../hooks';
import {InitialAvatar} from './ChatsPage';

/** Lists users; admins can add accounts, verify pending ones and delete others. */
export function AdminUsersPage() {
  const {user: me, authed} = useAuth();
  const users = useApi<User[]>('/api/admin/users');
  const [creating, setCreating] = useState(false);
  const [query, setQuery] = useState('');
  const [error, setError] = useState<string | null>(null);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = users.data ?? [];
    if (!q) return list;
    return list.filter((u) => u.display_name.toLowerCase().includes(q) || u.email.toLowerCase().includes(q));
  }, [users.data, query]);

  async function act(fn: () => Promise<unknown>) {
    setError(null);
    try {
      await fn();
      users.reload();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function verifyUser(u: User) {
    setError(null);
    try {
      const updated = await authed<User>(`/api/admin/users/${u.id}/verify`, {method: 'POST'});
      users.setData((users.data ?? []).map((x) => (x.id === u.id ? updated : x)));
    } catch (e) {
      setError((e as Error).message);
    }
  }

  function remove(u: User) {
    if (!confirm(`删除用户「${u.display_name}」（${u.email}）？\n其 bot、规范、项目、环境变量和私聊会一并删除，且无法恢复。`)) return;
    void act(() => authed(`/api/admin/users/${u.id}`, {method: 'DELETE'}));
  }

  const total = users.data?.length ?? 0;
  const pending = users.data?.filter((u) => !u.is_verified).length ?? 0;

  return (
    <section>
      <PageHeader
        title="用户管理"
        subtitle={
          total > 0
            ? `共 ${total} 位成员${pending > 0 ? `（${pending} 位待验证）` : ''}。直接创建的账号无需邮箱验证即可登录。`
            : '直接创建的账号无需邮箱验证即可登录。'
        }
        actions={
          <>
            <Link
              to="/admin/usage"
              className="inline-flex items-center gap-1.5 rounded-full border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 transition-colors hover:bg-slate-50"
            >
              <Icon name="barChart" size={15} />
              用量看板
            </Link>
            <Button variant="primary" onClick={() => setCreating(true)}>
              新建用户
            </Button>
          </>
        }
      />
      {total > 1 && (
        <div className="mb-4 flex flex-wrap items-center gap-2">
          <SearchField
            label="搜索成员姓名或邮箱"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            className="w-full sm:max-w-xs"
          />
        </div>
      )}
      <Notice tone="error">{error ?? users.error}</Notice>
      {users.data === undefined ? (
        <Loading />
      ) : filtered.length === 0 ? (
        <EmptyState title="没有匹配的成员">换个关键词试试。</EmptyState>
      ) : (
        <Card>
          <ul className="divide-y divide-slate-200">
            {filtered.map((u) => (
              <li key={u.id} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
                <div className="flex min-w-0 flex-1 items-center gap-3">
                  <InitialAvatar name={u.display_name} size={36} />
                  <div className="min-w-0 flex-1">
                    <p className="flex items-center gap-2 font-medium">
                      <span className="truncate">{u.display_name}</span>
                      {u.is_admin && <Badge tone="indigo">管理员</Badge>}
                      {u.id === me?.id && <Badge>我</Badge>}
                    </p>
                    <p className="truncate text-sm text-slate-500">{u.email}</p>
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  {u.is_verified ? (
                    <span className="text-sm text-emerald-700">已验证</span>
                  ) : (
                    <Button size="sm" onClick={() => void verifyUser(u)}>
                      通过验证
                    </Button>
                  )}
                  <Link
                    to={`/admin/usage?user=${u.id}`}
                    className="inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-sm font-medium text-slate-600 transition-colors hover:bg-slate-100 hover:text-slate-900"
                    title={`查看 ${u.display_name} 的 AI Token 用量`}
                  >
                    <Icon name="barChart" size={14} />
                    用量
                  </Link>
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
