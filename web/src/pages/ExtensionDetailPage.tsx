/**
 * @fileoverview One skill or plugin: metadata, files, fork, download.
 */
import {useEffect, useState} from 'react';
import type {FormEvent} from 'react';
import {Link, useNavigate, useParams} from 'react-router';

import {useAuth} from '../auth';
import {CategoryPicker, DEFAULT_CATEGORY} from '../components/CategoryPicker';
import {FileBrowser} from '../components/FileBrowser';
import {Icon} from '../components/icons';
import {Badge, Button, Card, Loading, Notice, Select, TextInput} from '../components/ui';
import {useApi} from '../hooks';
import type {Extension, ExtensionDetail, FileContent} from '../types';
import {KindBadge, NOTE_TEXT} from './ExtensionsPage';

/** Encodes a relative file path segment by segment for a URL. */
export function encodePath(path: string): string {
  return path.split('/').map(encodeURIComponent).join('/');
}

/** Shows and edits one extension. */
export function ExtensionDetailPage() {
  const {id} = useParams();
  const {user, token, authed} = useAuth();
  const navigate = useNavigate();
  const ext = useApi<ExtensionDetail>(`/api/extensions/${id}`);
  const [error, setError] = useState<string | null>(null);
  const base = `/api/extensions/${id}`;

  async function act(fn: () => Promise<unknown>) {
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function download() {
    const resp = await fetch(`${base}/download`, {headers: token ? {Authorization: `Bearer ${token}`} : {}});
    if (!resp.ok) throw new Error('下载失败');
    const href = URL.createObjectURL(await resp.blob());
    const a = document.createElement('a');
    a.href = href;
    a.download = `${ext.data?.name ?? 'extension'}.zip`;
    a.click();
    URL.revokeObjectURL(href);
  }

  if (ext.data === undefined) {
    return ext.error ? <Notice tone="error">{ext.error}</Notice> : <Loading />;
  }
  const x = ext.data;
  const mine = x.owner_id === user?.id;

  return (
    <section>
      <Link to="/skills" className="mb-3 inline-flex cursor-pointer items-center gap-1 text-sm text-slate-600 hover:text-slate-900">
        <Icon name="back" size={16} />
        Skill 与插件
      </Link>
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="mb-1 flex flex-wrap items-center gap-1.5">
            <KindBadge kind={x.kind} />
            {x.category && <Badge>{x.category}</Badge>}
            {x.is_preset && <Badge tone="amber">内置</Badge>}
            {mine && <Badge tone={x.visibility === 'public' ? 'emerald' : 'slate'}>{x.visibility === 'public' ? '公开' : '私有'}</Badge>}
          </div>
          <h1 className="text-xl font-semibold break-words text-slate-900">{x.title || x.name}</h1>
          <p className="font-mono text-xs text-slate-500">{x.name}</p>
          <p className="mt-1 text-sm text-slate-600">{x.description}</p>
          <p className="mt-1 text-xs text-slate-500">
            {x.is_preset ? '内置' : `作者 ${x.owner_name ?? '-'}`}
            {x.source_url?.startsWith('local:') && <>{` · 来自本机 ${x.source_url.slice(6)}`}</>}
            {x.source_url?.startsWith('http') && (
              <>
                {' · '}
                <a href={x.source_url} target="_blank" rel="noreferrer" className="cursor-pointer underline">
                  来源
                </a>
              </>
            )}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button onClick={() => void act(download)}>
            <Icon name="download" size={16} />
            下载
          </Button>
          {!mine && (
            <Button
              onClick={() =>
                void act(async () => {
                  const copy = await authed<Extension>(`${base}/fork`, {method: 'POST'});
                  navigate(`/skills/${copy.id}`);
                })
              }
            >
              Fork
            </Button>
          )}
          {mine && (
            <Button
              variant="danger"
              onClick={() =>
                confirm(`删除「${x.title || x.name}」？已挂载它的 bot 会自动卸载。`) &&
                void act(async () => {
                  await authed(base, {method: 'DELETE'});
                  navigate('/skills?tab=mine');
                })
              }
            >
              删除
            </Button>
          )}
        </div>
      </div>
      <Notice tone="error">{error}</Notice>
      {x.notes.map((n) => (
        <Notice key={n} tone="warning">
          {NOTE_TEXT[n] ?? n}
        </Notice>
      ))}
      {mine && <MetaForm ext={x} onSaved={ext.reload} />}
      {!x.can_edit && x.is_preset && <Notice tone="info">内置条目只读。Fork 一份即可修改。</Notice>}
      <Card className="p-3 sm:p-4">
        <FileBrowser
          key={x.id}
          files={x.files}
          load={(p) => authed<FileContent>(`${base}/files/${encodePath(p)}`)}
          save={
            x.can_edit
              ? async (p, content) => {
                  await authed(`${base}/files/${encodePath(p)}`, {method: 'PUT', body: {content}});
                }
              : undefined
          }
          remove={
            x.can_edit
              ? async (p) => {
                  await authed(`${base}/files/${encodePath(p)}`, {method: 'DELETE'});
                }
              : undefined
          }
          onChanged={ext.reload}
        />
      </Card>
    </section>
  );
}

/** Title, category and visibility of an extension the user owns. */
function MetaForm({ext, onSaved}: {ext: Extension; onSaved(): void}) {
  const {authed} = useAuth();
  const [form, setForm] = useState({title: ext.title, category: ext.category, visibility: ext.visibility});
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const dirty = form.title !== ext.title || form.category !== ext.category || form.visibility !== ext.visibility;

  useEffect(() => {
    setForm({title: ext.title, category: ext.category, visibility: ext.visibility});
  }, [ext.title, ext.category, ext.visibility]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setSaved(false);
    try {
      await authed(`/api/extensions/${ext.id}`, {method: 'PATCH', body: {...form, category: form.category.trim() || DEFAULT_CATEGORY}});
      setSaved(true);
      onSaved();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  return (
    <Card className="mb-4 p-4">
      <form onSubmit={submit}>
        <Notice tone="error">{error}</Notice>
        <div className="grid gap-x-3 sm:grid-cols-2">
          <TextInput label="标题" maxLength={120} value={form.title} onChange={(e) => setForm({...form, title: e.target.value})} />
          <Select
            label="可见性"
            value={form.visibility}
            onChange={(e) => setForm({...form, visibility: e.target.value as Extension['visibility']})}
            options={[
              {value: 'private', label: '私有'},
              {value: 'public', label: '公开到市场'},
            ]}
          />
        </div>
        <CategoryPicker value={form.category} onChange={(category) => setForm({...form, category})} />
        <div className="flex items-center justify-end gap-3">
          {saved && !dirty && <span className="text-xs text-emerald-700">已保存</span>}
          <Button type="submit" size="sm" variant="primary" disabled={!dirty}>
            保存信息
          </Button>
        </div>
      </form>
    </Card>
  );
}
