/**
 * @fileoverview Projects: create a project directory with any number of repos
 * (cloned from an address, new and empty, or existing), and manage them.
 */
import {useEffect, useState} from 'react';
import type {FormEvent} from 'react';

import {useAuth} from '../auth';
import {DangerRulesEditor, toDangerConfig, toDangerValue} from '../components/DangerRules';
import {MemoryModal} from '../components/MemoryPanel';
import {Icon} from '../components/icons';
import {Badge, Button, Card, EmptyState, Loading, Modal, Notice, PageHeader, TextInput} from '../components/ui';
import {useApi} from '../hooks';
import type {Project, Repo} from '../types';

const DIR_RE = /^[A-Za-z0-9][A-Za-z0-9._-]*$/;

/** The folder name a clone of `url` gets by default, like `git clone`. */
export function repoNameFromUrl(url: string): string {
  const last = url.trim().replace(/\/+$/, '').split(/[/:]/).pop() ?? '';
  return last.replace(/\.git$/, '').replace(/[^A-Za-z0-9._-]+/g, '-').replace(/^[.-]+|[.-]+$/g, '');
}

/** Lists accessible projects with their repos. */
export function ProjectsPage() {
  const projects = useApi<Project[]>('/api/projects');
  const [creating, setCreating] = useState(false);
  const [addingTo, setAddingTo] = useState<Project | null>(null);
  const [rulesFor, setRulesFor] = useState<Project | null>(null);
  const [memoryFor, setMemoryFor] = useState<Project | null>(null);
  const [error, setError] = useState<string | null>(null);
  const {authed} = useAuth();
  const cloning = projects.data?.some((p) => p.repos.some((r) => r.status === 'cloning')) ?? false;
  const {reload} = projects;

  useEffect(() => {
    if (!cloning) return;
    const timer = setInterval(reload, 3000);
    return () => clearInterval(timer);
  }, [cloning, reload]);

  const retry = async (p: Project, repoId: number) => {
    try {
      await authed(`/api/projects/${p.id}/repos/${repoId}/clone`, {method: 'POST'});
      projects.reload();
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const detach = async (p: Project, repoId: number, name: string) => {
    if (!confirm(`从项目移除仓库「${name}」？磁盘上的文件会保留。`)) return;
    try {
      await authed(`/api/projects/${p.id}/repos/${repoId}`, {method: 'DELETE'});
      projects.reload();
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const remove = async (p: Project) => {
    if (!confirm(`删除项目「${p.name}」？项目的群聊会一并删除，磁盘上的文件会保留。`)) return;
    try {
      await authed(`/api/projects/${p.id}`, {method: 'DELETE'});
      projects.reload();
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <section>
      <PageHeader
        title="项目"
        subtitle="项目是服务器上的一个目录，可挂多个仓库（填地址自动 clone）；群聊必须绑定项目。"
        actions={
          <Button variant="primary" onClick={() => setCreating(true)}>
            <Icon name="plus" size={16} />
            新建项目
          </Button>
        }
      />
      <Notice tone="error">{error ?? projects.error}</Notice>
      {projects.data === undefined ? (
        <Loading />
      ) : projects.data.length === 0 ? (
        <EmptyState title="还没有项目">新建一个项目，在服务器上创建目录，并 clone 或新建它的仓库。</EmptyState>
      ) : (
        <div className="grid gap-4 lg:grid-cols-2">
          {projects.data.map((p) => (
            <Card key={p.id}>
              <div className="flex items-start gap-3 border-b border-slate-100 px-4 py-3">
                <Icon name="folder" className="mt-0.5 shrink-0 text-indigo-600" />
                <div className="min-w-0 flex-1">
                  <p className="flex flex-wrap items-center gap-2">
                    <span className="font-semibold text-slate-900">{p.name}</span>
                    {!p.is_owner && <Badge>{p.owner_name} 的项目</Badge>}
                  </p>
                  {p.description && <p className="mt-0.5 text-sm text-slate-600">{p.description}</p>}
                  <p className="mt-0.5 truncate font-mono text-xs text-slate-500" title={p.path}>
                    {p.path}
                  </p>
                </div>
                <Button size="sm" variant="ghost" onClick={() => setMemoryFor(p)} aria-label={`${p.name} 的项目记忆`}>
                  <Icon name="brain" size={16} />
                  <span className="hidden sm:inline">项目记忆</span>
                </Button>
                {p.is_owner && (
                  <>
                    <Button size="sm" variant="ghost" onClick={() => setRulesFor(p)} aria-label={`${p.name} 的安全规则`}>
                      <Icon name="shield" size={16} />
                      <span className="hidden sm:inline">安全规则</span>
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => remove(p)} aria-label={`删除项目 ${p.name}`}>
                      删除
                    </Button>
                  </>
                )}
              </div>
              <ul className="divide-y divide-slate-100">
                {p.repos.map((r) => (
                  <RepoRow
                    key={r.id}
                    repo={r}
                    canEdit={p.is_owner}
                    onRetry={() => retry(p, r.id)}
                    onDetach={() => detach(p, r.id, r.name)}
                  />
                ))}
                {p.repos.length === 0 && <li className="px-4 py-2 text-sm text-slate-500">还没有仓库</li>}
              </ul>
              {p.is_owner && (
                <div className="px-4 py-2">
                  <Button size="sm" variant="ghost" onClick={() => setAddingTo(p)}>
                    <Icon name="plus" size={14} />
                    添加仓库
                  </Button>
                </div>
              )}
            </Card>
          ))}
        </div>
      )}
      <ProjectForm
        open={creating}
        onClose={() => setCreating(false)}
        onSaved={() => {
          setCreating(false);
          projects.reload();
        }}
      />
      {addingTo && (
        <RepoForm
          project={addingTo}
          onClose={() => setAddingTo(null)}
          onSaved={() => {
            setAddingTo(null);
            projects.reload();
          }}
        />
      )}
      {rulesFor && (
        <ProjectRulesForm
          project={rulesFor}
          onClose={() => setRulesFor(null)}
          onSaved={() => {
            setRulesFor(null);
            projects.reload();
          }}
        />
      )}
      {memoryFor && (
        <MemoryModal
          open
          title={`${memoryFor.name} 的项目记忆`}
          path={`/api/projects/${memoryFor.id}/memories`}
          hint="项目级记忆对本项目下的所有群聊与 Bot 自动生效。群聊中 Bot 会自主维护，后台也会自动提炼长期要点。"
          emptyHint="还没有项目记忆。在项目群聊里交流即可自动沉淀，也可以点击上方手动添加。"
          onClose={() => setMemoryFor(null)}
        />
      )}
    </section>
  );
}

/** Edits the danger-rule overrides that apply to every bot in the project's group chats. */
function ProjectRulesForm({project, onClose, onSaved}: {project: Project; onClose(): void; onSaved(): void}) {
  const {authed} = useAuth();
  const [value, setValue] = useState(() => toDangerValue(project.danger_config));
  const [error, setError] = useState<string | null>(null);

  const save = async () => {
    setError(null);
    try {
      await authed(`/api/projects/${project.id}`, {method: 'PATCH', body: {danger_config: toDangerConfig(value)}});
      onSaved();
    } catch (err) {
      setError((err as Error).message);
    }
  };

  return (
    <Modal open wide title={`${project.name} 的安全规则`} onClose={onClose}>
      <p className="mb-4 text-sm text-slate-600">
        对该项目群聊里的所有 Bot 生效，与 Bot 自身的规则合并。关闭的内置规则会直接放行。
      </p>
      <Notice tone="error">{error}</Notice>
      <DangerRulesEditor value={value} onChange={setValue} />
      <div className="mt-4 flex justify-end gap-2">
        <Button onClick={onClose}>取消</Button>
        <Button variant="primary" onClick={save}>
          保存
        </Button>
      </div>
    </Modal>
  );
}

function RepoRow({repo, canEdit, onRetry, onDetach}: {repo: Repo; canEdit: boolean; onRetry(): void; onDetach(): void}) {
  return (
    <li className="px-4 py-2">
      <div className="flex items-center gap-2">
        <Icon name="terminal" size={16} className="shrink-0 text-slate-500" />
        <span className="text-sm font-medium">{repo.name}</span>
        {repo.status === 'cloning' && <Badge tone="indigo">clone 中</Badge>}
        {repo.status === 'failed' && <Badge tone="red">clone 失败</Badge>}
        {repo.status !== 'cloning' && repo.status !== 'failed' && !repo.is_git && <Badge tone="amber">非 git</Badge>}
        <span className="min-w-0 flex-1 truncate font-mono text-xs text-slate-500" title={repo.url ?? repo.path}>
          {repo.url ?? repo.path}
        </span>
        {canEdit && repo.status === 'failed' && (
          <Button size="sm" variant="ghost" onClick={onRetry} aria-label={`重试 clone ${repo.name}`}>
            重试
          </Button>
        )}
        {canEdit && (
          <button
            type="button"
            aria-label={`移除仓库 ${repo.name}`}
            onClick={onDetach}
            className="cursor-pointer rounded p-1 text-slate-500 hover:bg-slate-100 hover:text-slate-800"
          >
            <Icon name="close" size={14} />
          </button>
        )}
      </div>
      {repo.status === 'failed' && repo.error && (
        <p className="mt-1 whitespace-pre-wrap break-all pl-6 font-mono text-xs text-red-700">{repo.error}</p>
      )}
    </li>
  );
}

interface RepoDraft {
  url: string;
  name: string;
}

/** Editable list of repos for a new project: an address to clone, or a name for an empty repo. */
function RepoDrafts({value, onChange}: {value: RepoDraft[]; onChange(v: RepoDraft[]): void}) {
  const set = (i: number, patch: Partial<RepoDraft>) => onChange(value.map((d, j) => (j === i ? {...d, ...patch} : d)));
  return (
    <fieldset className="mb-4">
      <legend className="mb-1 text-sm font-medium text-slate-700">仓库</legend>
      <p className="mb-2 text-xs text-slate-600">
        填仓库地址会在后台自动 clone；只填目录名则新建空仓库。不添加时，项目目录本身就是一个仓库（git init）。
      </p>
      <ul className="space-y-2">
        {value.map((d, i) => (
          <li key={i} className="flex flex-col gap-2 rounded-md border border-slate-200 p-2 sm:flex-row sm:items-start">
            <input
              aria-label={`仓库 ${i + 1} 地址`}
              value={d.url}
              onChange={(e) => set(i, {url: e.target.value})}
              placeholder="https://github.com/org/app.git 或 git@github.com:org/app.git"
              className="min-w-0 flex-[2] rounded-md border border-slate-300 px-3 py-1.5 font-mono text-sm focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
            />
            <div className="flex min-w-0 flex-1 gap-2">
              <input
                aria-label={`仓库 ${i + 1} 目录名`}
                value={d.name}
                onChange={(e) => set(i, {name: e.target.value})}
                placeholder={repoNameFromUrl(d.url) || '目录名'}
                className="min-w-0 flex-1 rounded-md border border-slate-300 px-3 py-1.5 text-sm focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
              />
              <button
                type="button"
                aria-label={`删除仓库 ${i + 1}`}
                onClick={() => onChange(value.filter((_, j) => j !== i))}
                className="cursor-pointer rounded p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-800"
              >
                <Icon name="close" size={14} />
              </button>
            </div>
          </li>
        ))}
      </ul>
      <Button size="sm" variant="ghost" onClick={() => onChange([...value, {url: '', name: ''}])}>
        <Icon name="plus" size={14} />
        添加仓库
      </Button>
    </fieldset>
  );
}

function ProjectForm({open, onClose, onSaved}: {open: boolean; onClose(): void; onSaved(): void}) {
  const {authed, user} = useAuth();
  const [name, setName] = useState('');
  const [dir, setDir] = useState('');
  const [dirTouched, setDirTouched] = useState(false);
  const [description, setDescription] = useState('');
  const [path, setPath] = useState('');
  const [repos, setRepos] = useState<RepoDraft[]>([]);
  const [error, setError] = useState<string | null>(null);
  const adopting = path.trim() !== '';
  const autoDir = DIR_RE.test(name.trim()) ? name.trim() : '';
  const effectiveDir = dirTouched ? dir : autoDir;

  const reset = () => {
    setName('');
    setDir('');
    setDirTouched(false);
    setDescription('');
    setPath('');
    setRepos([]);
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    const body = {
      name: name.trim(),
      dir: adopting ? null : effectiveDir.trim() || null,
      description,
      path: adopting ? path.trim() : null,
      repos: repos
        .filter((r) => r.url.trim() || r.name.trim())
        .map((r) => ({url: r.url.trim() || null, name: r.name.trim() || null})),
    };
    try {
      await authed('/api/projects', {body});
      reset();
      onSaved();
    } catch (err) {
      setError((err as Error).message);
    }
  };

  return (
    <Modal open={open} wide title="新建项目" onClose={onClose}>
      <form onSubmit={submit}>
        <Notice tone="error">{error}</Notice>
        <TextInput label="项目名称" value={name} onChange={(e) => setName(e.target.value)} required maxLength={64} hint="显示用，可以用中文" />
        {!adopting && (
          <TextInput
            label="目录名"
            value={effectiveDir}
            onChange={(e) => {
              setDirTouched(true);
              setDir(e.target.value);
            }}
            required
            pattern="[A-Za-z0-9][A-Za-z0-9._\-]*"
            maxLength={64}
            placeholder="例如 shop"
            hint="服务器上的文件夹名：字母、数字、点、下划线或连字符"
          />
        )}
        <TextInput label="描述" value={description} onChange={(e) => setDescription(e.target.value)} />
        <RepoDrafts value={repos} onChange={setRepos} />
        <details className="mb-4 text-sm">
          <summary className="cursor-pointer text-slate-700">使用服务器上已有目录</summary>
          <div className="mt-2">
            <TextInput
              label="已有目录（可选）"
              value={path}
              onChange={(e) => setPath(e.target.value)}
              placeholder="留空则在项目根目录下新建"
              hint={user?.is_admin ? '管理员可指定服务器上任意已有目录。' : '只能指定项目根目录内的已有目录。'}
            />
          </div>
        </details>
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

type RepoMode = 'url' | 'new' | 'path';
const MODES: {key: RepoMode; label: string}[] = [
  {key: 'url', label: '仓库地址'},
  {key: 'new', label: '新建空仓库'},
  {key: 'path', label: '已有目录'},
];

function RepoForm({project, onClose, onSaved}: {project: Project; onClose(): void; onSaved(): void}) {
  const {authed} = useAuth();
  const [mode, setMode] = useState<RepoMode>('url');
  const [url, setUrl] = useState('');
  const [name, setName] = useState('');
  const [path, setPath] = useState('');
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    const body =
      mode === 'url'
        ? {url: url.trim(), name: name.trim() || null}
        : mode === 'new'
          ? {name: name.trim()}
          : {name: name.trim(), path: path.trim()};
    try {
      await authed(`/api/projects/${project.id}/repos`, {body});
      onSaved();
    } catch (err) {
      setError((err as Error).message);
    }
  };

  return (
    <Modal open title={`添加仓库到 ${project.name}`} onClose={onClose}>
      <form onSubmit={submit}>
        <Notice tone="error">{error}</Notice>
        <div role="radiogroup" aria-label="添加方式" className="mb-4 inline-flex rounded-md border border-slate-200 p-0.5">
          {MODES.map((m) => (
            <button
              key={m.key}
              type="button"
              role="radio"
              aria-checked={mode === m.key}
              onClick={() => setMode(m.key)}
              className={`cursor-pointer rounded px-3 py-1 text-sm ${
                mode === m.key ? 'bg-indigo-600 text-white' : 'text-slate-700 hover:bg-slate-100'
              }`}
            >
              {m.label}
            </button>
          ))}
        </div>
        {mode === 'url' && (
          <TextInput
            label="仓库地址"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            required
            placeholder="https://github.com/org/app.git"
            hint="后台自动 clone。私有仓库需要服务器已配置 git 凭据（SSH key 或 credential helper）。"
          />
        )}
        <TextInput
          label="目录名"
          value={name}
          onChange={(e) => setName(e.target.value)}
          required={mode !== 'url'}
          pattern="[A-Za-z0-9][A-Za-z0-9._\-]*"
          placeholder={mode === 'url' ? repoNameFromUrl(url) || '默认取地址最后一段' : '例如 web'}
          hint={mode === 'path' ? '在项目中显示的名字' : `放在 ${project.path}/<目录名>`}
        />
        {mode === 'path' && (
          <TextInput
            label="路径"
            value={path}
            onChange={(e) => setPath(e.target.value)}
            required
            hint="相对路径从项目目录算起；也可填写绝对路径。"
          />
        )}
        <div className="flex justify-end gap-2">
          <Button onClick={onClose}>取消</Button>
          <Button type="submit" variant="primary">
            添加
          </Button>
        </div>
      </form>
    </Modal>
  );
}
