/**
 * @fileoverview Spec market: browse public specs and templates, manage your own.
 */
import {useState} from 'react';
import type {FormEvent} from 'react';

import {useAuth} from '../auth';
import {Markdown} from '../components/Markdown';
import {
  Badge,
  Button,
  Card,
  EmptyState,
  Loading,
  Modal,
  Notice,
  PageHeader,
  Select,
  TextArea,
  TextInput,
} from '../components/ui';
import {useApi} from '../hooks';
import type {Spec} from '../types';

type Scope = 'market' | 'mine';

/** Lists specs with tabs, category filter and search. */
export function SpecsPage() {
  const {user, authed} = useAuth();
  const [scope, setScope] = useState<Scope>('market');
  const [category, setCategory] = useState('');
  const [q, setQ] = useState('');
  const params = new URLSearchParams({scope});
  if (category) params.set('category', category);
  if (q) params.set('q', q);
  const specs = useApi<Spec[]>(`/api/specs?${params}`);
  const categories = useApi<string[]>('/api/specs/categories');
  const [viewing, setViewing] = useState<Spec | null>(null);
  const [editing, setEditing] = useState<Partial<Spec> | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function act(fn: () => Promise<unknown>) {
    setError(null);
    try {
      await fn();
      specs.reload();
      categories.reload();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  return (
    <section>
      <PageHeader
        title="规范市场"
        subtitle="规范会注入 bot 的系统提示词，约束它的输出方式。"
        actions={
          <Button variant="primary" onClick={() => setEditing({visibility: 'private', category: '编程'})}>
            新建规范
          </Button>
        }
      />
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <div role="tablist" className="inline-flex rounded-lg bg-slate-100 p-0.5">
          {(['market', 'mine'] as const).map((s) => (
            <button
              key={s}
              role="tab"
              aria-selected={scope === s}
              onClick={() => setScope(s)}
              className={`cursor-pointer rounded-md px-3 py-1 text-sm ${scope === s ? 'bg-white font-medium shadow-sm' : 'text-slate-600'}`}
            >
              {s === 'market' ? '市场' : '我的'}
            </button>
          ))}
        </div>
        <select
          aria-label="分类"
          value={category}
          onChange={(e) => setCategory(e.target.value)}
          className="rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-sm"
        >
          <option value="">全部分类</option>
          {categories.data?.map((c) => (
            <option key={c}>{c}</option>
          ))}
        </select>
        <input
          type="search"
          aria-label="搜索"
          placeholder="搜索标题或描述"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          className="min-w-0 flex-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
        />
      </div>
      <Notice tone="error">{error ?? specs.error}</Notice>
      {specs.data === undefined ? (
        <Loading />
      ) : specs.data.length === 0 ? (
        <EmptyState title="还没有规范">新建一个，或从市场里 fork 模板。</EmptyState>
      ) : (
        <ul className="grid gap-3 sm:grid-cols-2">
          {specs.data.map((s) => (
            <li key={s.id}>
              <Card className="flex h-full flex-col p-4">
                <button onClick={() => setViewing(s)} className="cursor-pointer text-left">
                  <div className="mb-1 flex flex-wrap items-center gap-1.5">
                    <Badge tone="indigo">{s.category}</Badge>
                    {s.is_preset && <Badge tone="amber">模板</Badge>}
                    {s.owner_id === user?.id && <Badge tone={s.visibility === 'public' ? 'emerald' : 'slate'}>{s.visibility === 'public' ? '公开' : '私有'}</Badge>}
                  </div>
                  <h3 className="font-medium text-slate-900">{s.title}</h3>
                  <p className="mt-1 line-clamp-2 text-sm text-slate-500">{s.description || s.content.slice(0, 80)}</p>
                </button>
                <div className="mt-auto flex items-center justify-between pt-3 text-xs text-slate-400">
                  <span>{s.is_preset ? '内置' : s.owner_name}</span>
                  <span className="flex gap-1">
                    {s.can_edit && (
                      <Button size="sm" variant="ghost" onClick={() => setEditing(s)}>编辑</Button>
                    )}
                    {s.owner_id === user?.id ? (
                      <>
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() => confirm(`删除规范「${s.title}」？`) && act(() => authed(`/api/specs/${s.id}`, {method: 'DELETE'}))}
                        >
                          删除
                        </Button>
                      </>
                    ) : (
                      <Button size="sm" variant="ghost" onClick={() => act(() => authed(`/api/specs/${s.id}/fork`, {method: 'POST'}))}>
                        Fork
                      </Button>
                    )}
                  </span>
                </div>
              </Card>
            </li>
          ))}
        </ul>
      )}
      <Modal open={viewing !== null} title={viewing?.title ?? ''} onClose={() => setViewing(null)} wide maximizable>
        {viewing && <Markdown>{viewing.content}</Markdown>}
      </Modal>
      {editing && (
        <SpecEditor
          initial={editing}
          categories={categories.data ?? []}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            specs.reload();
            categories.reload();
          }}
        />
      )}
    </section>
  );
}

/** Create/edit form with a live preview toggle. */
function SpecEditor({
  initial,
  categories,
  onClose,
  onSaved,
}: {
  initial: Partial<Spec>;
  categories: string[];
  onClose(): void;
  onSaved(): void;
}) {
  const {authed} = useAuth();
  const [form, setForm] = useState({
    title: initial.title ?? '',
    category: initial.category ?? '编程',
    description: initial.description ?? '',
    content: initial.content ?? '',
    visibility: initial.visibility ?? 'private',
  });
  const [preview, setPreview] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const preset = Boolean(initial.is_preset);
  const set = (k: keyof typeof form) => (e: {target: {value: string}}) => setForm({...form, [k]: e.target.value});

  async function submit(e: FormEvent) {
    e.preventDefault();
    try {
      if (initial.id) await authed(`/api/specs/${initial.id}`, {method: 'PATCH', body: form});
      else await authed('/api/specs', {body: form});
      onSaved();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function reset() {
    if (!confirm('恢复为内置的默认内容？当前修改会丢失。')) return;
    try {
      await authed(`/api/specs/${initial.id}/reset`, {method: 'POST'});
      onSaved();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  return (
    <Modal open title={preset ? '编辑内置模板' : initial.id ? '编辑规范' : '新建规范'} onClose={onClose} wide maximizable>
      <form onSubmit={submit} className="flex h-full flex-col">
        <Notice tone="error">{error}</Notice>
        {preset && <Notice tone="info">这是内置模板，修改对所有用户生效，并且重启后会保留。</Notice>}
        <TextInput label="标题" required maxLength={120} value={form.title} onChange={set('title')} />
        <div className="grid gap-x-3 sm:grid-cols-2">
          <TextInput label="分类" required list="spec-categories" maxLength={40} value={form.category} onChange={set('category')} />
          <datalist id="spec-categories">
            {categories.map((c) => (
              <option key={c} value={c} />
            ))}
          </datalist>
          {!preset && (
          <Select
            label="可见性"
            value={form.visibility}
            onChange={set('visibility')}
            options={[
              {value: 'private', label: '私有'},
              {value: 'public', label: '公开到市场'},
            ]}
          />
          )}
        </div>
        <TextInput label="简介" maxLength={500} value={form.description} onChange={set('description')} />
        <div className="mb-1 flex justify-end">
          <Button size="sm" variant="ghost" onClick={() => setPreview(!preview)}>
            {preview ? '编辑' : '预览'}
          </Button>
        </div>
        {preview ? (
          <Card className="mb-4 p-4">
            <Markdown>{form.content || '_（空）_'}</Markdown>
          </Card>
        ) : (
          <TextArea label="正文（Markdown）" required rows={14} value={form.content} onChange={set('content')} />
        )}
        <div className="flex justify-end gap-2">
          {preset && (
            <Button variant="ghost" className="mr-auto" onClick={() => void reset()}>
              恢复默认
            </Button>
          )}
          <Button onClick={onClose}>取消</Button>
          <Button type="submit" variant="primary">保存</Button>
        </div>
      </form>
    </Modal>
  );
}
