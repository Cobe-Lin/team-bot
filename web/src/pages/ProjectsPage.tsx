/**
 * @fileoverview Projects: create a project directory with any number of repos
 * (cloned from an address, new and empty, or existing), and manage them.
 */
import {useEffect, useState} from 'react';
import type {FormEvent} from 'react';

import {useAuth} from '../auth';
import {copyText} from '../clipboard';
import {DangerRulesEditor, toDangerConfig, toDangerValue} from '../components/DangerRules';
import {MemoryModal} from '../components/MemoryPanel';
import {Icon} from '../components/icons';
import {Badge, Button, Card, EmptyState, Loading, Modal, Notice, PageHeader, TextInput} from '../components/ui';
import {useApi} from '../hooks';
import type {Project, Repo, ServerSshKey, SshKeyTest} from '../types';

const DIR_RE = /^[A-Za-z0-9][A-Za-z0-9._-]*$/;
const AUTH_ERROR_RE =
  /permission denied \(publickey\)|host key verification failed|could not read from remote repository|authentication failed|could not read username/i;

/** The folder name a clone of `url` gets by default, like `git clone`. */
export function repoNameFromUrl(url: string): string {
  const last = url.trim().replace(/\/+$/, '').split(/[/:]/).pop() ?? '';
  return last.replace(/\.git$/, '').replace(/[^A-Za-z0-9._-]+/g, '-').replace(/^[.-]+|[.-]+$/g, '');
}

/** Extracts `host` (or `host:port`) from a Git URL such as `git@gitee.com:org/app.git`. */
export function gitHostFromUrl(url: string | null | undefined): string | null {
  const raw = (url ?? '').trim();
  if (!raw) return null;
  const scp = raw.match(/^(?:[A-Za-z0-9._-]+@)?([A-Za-z0-9.-]+):[^\s:]/);
  if (scp) return scp[1].toLowerCase();
  try {
    const parsed = new URL(raw);
    if (!parsed.hostname) return null;
    return parsed.port ? `${parsed.hostname.toLowerCase()}:${parsed.port}` : parsed.hostname.toLowerCase();
  } catch {
    return null;
  }
}

function isGitAuthError(error: string | null | undefined): boolean {
  return Boolean(error && AUTH_ERROR_RE.test(error));
}

function isHttpsUrl(url: string | null | undefined): boolean {
  return /^https?:\/\//i.test((url ?? '').trim());
}

const KNOWN_SSH_PLATFORMS: {host: string; label: string; keyUrl: string; deployHint: string}[] = [
  {
    host: 'gitee.com',
    label: 'Gitee',
    keyUrl: 'https://gitee.com/profile/sshkeys',
    deployHint: '个人设置 → 安全设置 → SSH 公钥（或单个仓库 → 管理 → 部署公钥管理）',
  },
  {
    host: 'github.com',
    label: 'GitHub',
    keyUrl: 'https://github.com/settings/ssh/new',
    deployHint: 'Settings → SSH and GPG keys → New SSH key（或单个仓库 → Settings → Deploy keys）',
  },
  {
    host: 'gitlab.com',
    label: 'GitLab',
    keyUrl: 'https://gitlab.com/-/user_settings/ssh_keys',
    deployHint: 'Preferences → SSH Keys（或单个仓库 → Settings → Repository → Deploy keys）',
  },
];

function sshPlatformFor(host: string | null | undefined) {
  const bare = (host ?? '').toLowerCase().split(':')[0];
  const matched = KNOWN_SSH_PLATFORMS.find((p) => p.host === bare);
  if (matched) return matched;
  return {
    host: host || 'gitee.com',
    label: bare || '代码托管平台',
    keyUrl: null,
    deployHint: bare
      ? `在 ${bare} 的「个人设置 → SSH 公钥」或对应仓库的「部署公钥」中添加`
      : '在代码托管平台的「个人设置 → SSH 公钥」或仓库「部署公钥」中添加',
  };
}

function formatElapsed(seconds: number): string {
  if (seconds < 60) return `${seconds}s`;
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return s ? `${m}m ${s}s` : `${m}m`;
}

interface SshGuideState {
  host?: string | null;
  repoName?: string;
  onRetry?: () => void;
}

/** Lists accessible projects with their repos. */
export function ProjectsPage() {
  const projects = useApi<Project[]>('/api/projects');
  const [creating, setCreating] = useState(false);
  const [addingTo, setAddingTo] = useState<Project | null>(null);
  const [rulesFor, setRulesFor] = useState<Project | null>(null);
  const [memoryFor, setMemoryFor] = useState<Project | null>(null);
  const [sshGuide, setSshGuide] = useState<SshGuideState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const {authed} = useAuth();
  const cloning = projects.data?.some((p) => p.repos.some((r) => r.status === 'cloning')) ?? false;
  const {reload} = projects;

  useEffect(() => {
    if (!cloning) return;
    const timer = setInterval(reload, 1500);
    return () => clearInterval(timer);
  }, [cloning, reload]);

  const retry = async (p: Project, repoId: number, shallow = false) => {
    try {
      await authed(`/api/projects/${p.id}/repos/${repoId}/clone`, {
        method: 'POST',
        ...(shallow ? {body: {shallow: true}} : {}),
      });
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
          <div className="flex flex-wrap items-center gap-2">
            <Button onClick={() => setSshGuide({})}>
              <Icon name="key" size={16} />
              SSH 公钥
            </Button>
            <Button variant="primary" onClick={() => setCreating(true)}>
              <Icon name="plus" size={16} />
              新建项目
            </Button>
          </div>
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
                    onRetry={(shallow = false) => retry(p, r.id, shallow)}
                    onDetach={() => detach(p, r.id, r.name)}
                    onOpenSsh={() =>
                      setSshGuide({
                        host: gitHostFromUrl(r.url),
                        repoName: r.name,
                        onRetry: p.is_owner ? () => void retry(p, r.id) : undefined,
                      })
                    }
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
        onOpenSsh={(host) => setSshGuide({host})}
        onSaved={() => {
          setCreating(false);
          projects.reload();
        }}
      />
      {addingTo && (
        <RepoForm
          project={addingTo}
          onClose={() => setAddingTo(null)}
          onOpenSsh={(host) => setSshGuide({host})}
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
      {sshGuide && (
        <SshKeyModal
          initialHost={sshGuide.host}
          repoName={sshGuide.repoName}
          onRetry={sshGuide.onRetry}
          onClose={() => setSshGuide(null)}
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

function RepoRow({
  repo,
  canEdit,
  onRetry,
  onDetach,
  onOpenSsh,
}: {
  repo: Repo;
  canEdit: boolean;
  onRetry(shallow?: boolean): void;
  onDetach(): void;
  onOpenSsh(): void;
}) {
  const showSshHelp = repo.status === 'failed' && isGitAuthError(repo.error);
  const host = gitHostFromUrl(repo.url);
  const platform = sshPlatformFor(host);
  const progress = repo.status === 'cloning' ? repo.clone_progress : null;
  return (
    <li className="px-4 py-2">
      <div className="flex items-center gap-2">
        <Icon name="terminal" size={16} className="shrink-0 text-slate-500" />
        <span className="text-sm font-medium">{repo.name}</span>
        {repo.status === 'cloning' && <Badge tone="indigo">{progress?.shallow ? '浅克隆中' : 'clone 中'}</Badge>}
        {repo.status === 'failed' && <Badge tone="red">clone 失败</Badge>}
        {repo.status !== 'cloning' && repo.status !== 'failed' && !repo.is_git && <Badge tone="amber">非 git</Badge>}
        <span className="min-w-0 flex-1 truncate font-mono text-xs text-slate-500" title={repo.url ?? repo.path}>
          {repo.url ?? repo.path}
        </span>
        {canEdit && repo.status === 'failed' && (
          <div className="flex items-center gap-1">
            <Button size="sm" variant="ghost" onClick={() => onRetry(false)} aria-label={`重试 clone ${repo.name}`}>
              重试
            </Button>
            <Button size="sm" variant="ghost" onClick={() => onRetry(true)} aria-label={`浅克隆重试 ${repo.name}`}>
              浅克隆重试
            </Button>
          </div>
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
      {repo.status === 'cloning' && (
        <div className="ml-6 mt-1.5 space-y-1">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-600">
            <span className="font-mono">
              {progress
                ? `${progress.stage}${progress.percent !== null ? ` ${progress.percent}%` : ''}${progress.detail ? ` · ${progress.detail}` : ''}`
                : '正在连接仓库并拉取数据…'}
            </span>
            {progress && progress.elapsed_seconds > 0 && (
              <span className="shrink-0 font-mono text-slate-400">已耗时 {formatElapsed(progress.elapsed_seconds)}</span>
            )}
          </div>
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
            {progress?.percent !== null && progress?.percent !== undefined ? (
              <div
                className="h-full rounded-full bg-indigo-500 transition-all duration-300"
                style={{width: `${Math.max(4, progress.percent)}%`}}
              />
            ) : (
              <div className="h-full w-1/3 animate-pulse rounded-full bg-indigo-300" />
            )}
          </div>
        </div>
      )}
      {repo.status === 'failed' && repo.error && (
        <p className="mt-1 whitespace-pre-wrap break-all pl-6 font-mono text-xs text-red-700">{repo.error}</p>
      )}
      {showSshHelp && (
        <div className="ml-6 mt-2 rounded-lg border border-amber-200 bg-amber-50/70 px-3 py-2 text-xs text-amber-950">
          <p className="leading-relaxed">
            服务器尚未获得 <span className="font-medium">{platform.label}</span> 仓库访问权限。请将服务器 SSH 公钥添加到{' '}
            {platform.label} 后再点「重试」。
            {isHttpsUrl(repo.url) && (
              <>
                {' '}
                当前是 HTTPS 地址，私有仓库建议改用 SSH 地址（如{' '}
                <code className="rounded bg-amber-100 px-1 py-0.5 font-mono">git@{host ?? 'gitee.com'}:org/repo.git</code>
                ）。
              </>
            )}
          </p>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <Button size="sm" onClick={onOpenSsh}>
              <Icon name="key" size={14} />
              配置 SSH 公钥
            </Button>
            {platform.keyUrl && (
              <a
                href={platform.keyUrl}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 font-medium text-indigo-700 hover:underline"
              >
                前往 {platform.label} 添加公钥
                <Icon name="external" size={12} />
              </a>
            )}
          </div>
        </div>
      )}
    </li>
  );
}

interface RepoDraft {
  url: string;
  name: string;
  shallow: boolean;
}

/** Editable list of repos for a new project: an address to clone, or a name for an empty repo. */
function RepoDrafts({
  value,
  onChange,
  onOpenSsh,
}: {
  value: RepoDraft[];
  onChange(v: RepoDraft[]): void;
  onOpenSsh(host?: string | null): void;
}) {
  const set = (i: number, patch: Partial<RepoDraft>) => onChange(value.map((d, j) => (j === i ? {...d, ...patch} : d)));
  const firstHost = value.map((d) => gitHostFromUrl(d.url)).find(Boolean) ?? null;
  return (
    <fieldset className="mb-4">
      <legend className="mb-1 text-sm font-medium text-slate-700">仓库</legend>
      <p className="mb-2 text-xs text-slate-600">
        填仓库地址会在后台自动 clone；只填目录名则新建空仓库。不添加时，项目目录本身就是一个仓库（git init）。私有仓库需先配置{' '}
        <button
          type="button"
          onClick={() => onOpenSsh(firstHost)}
          className="cursor-pointer font-medium text-indigo-700 hover:underline"
        >
          服务器 SSH 公钥
        </button>
        。
      </p>
      <ul className="space-y-2">
        {value.map((d, i) => (
          <li key={i} className="space-y-1.5 rounded-md border border-slate-200 p-2">
            <div className="flex flex-col gap-2 sm:flex-row sm:items-start">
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
            </div>
            {d.url.trim() && (
              <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs text-slate-600">
                <input
                  type="checkbox"
                  checked={d.shallow}
                  onChange={(e) => set(i, {shallow: e.target.checked})}
                  className="rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                />
                浅克隆（--depth 1，仅拉取最新提交，大仓库更快）
              </label>
            )}
          </li>
        ))}
      </ul>
      <Button size="sm" variant="ghost" onClick={() => onChange([...value, {url: '', name: '', shallow: false}])}>
        <Icon name="plus" size={14} />
        添加仓库
      </Button>
    </fieldset>
  );
}

function ProjectForm({
  open,
  onClose,
  onOpenSsh,
  onSaved,
}: {
  open: boolean;
  onClose(): void;
  onOpenSsh(host?: string | null): void;
  onSaved(): void;
}) {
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
        .map((r) => ({url: r.url.trim() || null, name: r.name.trim() || null, shallow: r.shallow})),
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
        <RepoDrafts value={repos} onChange={setRepos} onOpenSsh={onOpenSsh} />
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

function RepoForm({
  project,
  onClose,
  onOpenSsh,
  onSaved,
}: {
  project: Project;
  onClose(): void;
  onOpenSsh(host?: string | null): void;
  onSaved(): void;
}) {
  const {authed} = useAuth();
  const [mode, setMode] = useState<RepoMode>('url');
  const [url, setUrl] = useState('');
  const [name, setName] = useState('');
  const [path, setPath] = useState('');
  const [shallow, setShallow] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    const body =
      mode === 'url'
        ? {url: url.trim(), name: name.trim() || null, shallow}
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
          <div className="mb-1">
            <TextInput
              label="仓库地址"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              required
              placeholder="git@gitee.com:org/app.git 或 https://github.com/org/app.git"
              hint="后台自动 clone。私有仓库建议使用 SSH 地址并先添加服务器 SSH 公钥。"
            />
            <div className="-mt-2 mb-3 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-600">
              <label className="inline-flex cursor-pointer items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={shallow}
                  onChange={(e) => setShallow(e.target.checked)}
                  className="rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                />
                浅克隆（--depth 1，仅拉取最新提交，大仓库更快）
              </label>
              <span>
                还没配置权限？{' '}
                <button
                  type="button"
                  onClick={() => onOpenSsh(gitHostFromUrl(url))}
                  className="cursor-pointer font-medium text-indigo-700 hover:underline"
                >
                  查看服务器 SSH 公钥
                </button>
              </span>
            </div>
          </div>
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

/** Displays or generates the server's default SSH public key and tests host auth. */
function SshKeyModal({
  initialHost,
  repoName,
  onRetry,
  onClose,
}: {
  initialHost?: string | null;
  repoName?: string;
  onRetry?: () => void;
  onClose(): void;
}) {
  const {authed} = useAuth();
  const [info, setInfo] = useState<ServerSshKey | null>(null);
  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [copied, setCopied] = useState(false);
  const [host, setHost] = useState(initialHost || 'gitee.com');
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<SshKeyTest | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    setError(null);
    authed<ServerSshKey>('/api/projects/ssh-key')
      .then((res) => {
        if (alive) setInfo(res);
      })
      .catch((e: Error) => {
        if (alive) setError(e.message);
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [authed]);

  const generate = async () => {
    setGenerating(true);
    setError(null);
    try {
      const res = await authed<ServerSshKey>('/api/projects/ssh-key', {method: 'POST'});
      setInfo(res);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setGenerating(false);
    }
  };

  const copy = async () => {
    if (!info?.public_key) return;
    if (await copyText(info.public_key)) {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    }
  };

  const runTest = async (targetHost = host) => {
    const cleaned = targetHost.trim();
    if (!cleaned) return;
    setTesting(true);
    setError(null);
    setTestResult(null);
    try {
      const res = await authed<SshKeyTest>('/api/projects/ssh-key/test', {body: {host: cleaned}});
      setTestResult(res);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setTesting(false);
    }
  };

  const platform = sshPlatformFor(host);

  return (
    <Modal open wide title="服务器 SSH 公钥（拉取私有仓库）" onClose={onClose}>
      <Notice tone="error">{error}</Notice>
      {loading ? (
        <Loading />
      ) : !info?.exists ? (
        <div className="space-y-4">
          <p className="text-sm leading-relaxed text-slate-700">
            这台服务器还没有默认 SSH 密钥（<code className="rounded bg-slate-100 px-1 py-0.5 font-mono text-xs">~/.ssh/id_ed25519</code>
            ）。一键生成后，把公钥粘贴到 Gitee / GitHub / GitLab，即可直接 clone 和拉取私有仓库。
          </p>
          <Button variant="primary" disabled={generating} onClick={() => void generate()}>
            <Icon name="key" size={16} />
            {generating ? '生成中…' : '一键生成 SSH 密钥'}
          </Button>
        </div>
      ) : (
        <div className="space-y-4 text-sm text-slate-700">
          <div>
            <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2">
              <span className="font-medium text-slate-900">1. 复制服务器公钥</span>
              <div className="flex items-center gap-2">
                {info.fingerprint && (
                  <span className="font-mono text-xs text-slate-500" title={info.fingerprint}>
                    {info.fingerprint}
                  </span>
                )}
                <Button size="sm" variant="primary" onClick={() => void copy()}>
                  <Icon name={copied ? 'check' : 'copy'} size={14} />
                  {copied ? '已复制公钥' : '复制公钥'}
                </Button>
              </div>
            </div>
            <pre className="overflow-x-auto whitespace-pre-wrap break-all rounded-lg border border-slate-200 bg-slate-50 p-3 font-mono text-xs text-slate-800 select-all">
              {info.public_key}
            </pre>
          </div>

          <div className="space-y-2">
            <p className="font-medium text-slate-900">2. 添加到代码托管平台</p>
            <p className="text-xs leading-relaxed text-slate-600">{platform.deployHint}</p>
            <div className="flex flex-wrap gap-2">
              {KNOWN_SSH_PLATFORMS.map((p) => {
                const active = p.host === host.toLowerCase().split(':')[0];
                return (
                  <a
                    key={p.host}
                    href={p.keyUrl}
                    target="_blank"
                    rel="noreferrer"
                    className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium transition ${
                      active
                        ? 'border-indigo-300 bg-indigo-50 text-indigo-800 hover:bg-indigo-100'
                        : 'border-slate-200 bg-white text-slate-700 hover:bg-slate-50'
                    }`}
                  >
                    前往 {p.label} 添加公钥
                    <Icon name="external" size={12} />
                  </a>
                );
              })}
            </div>
          </div>

          <div className="space-y-2 border-t border-slate-100 pt-3">
            <p className="font-medium text-slate-900">3. 验证是否已生效</p>
            <div className="flex flex-wrap items-center gap-2">
              <input
                aria-label="测试主机"
                value={host}
                onChange={(e) => setHost(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    e.preventDefault();
                    void runTest();
                  }
                }}
                placeholder="gitee.com 或 github.com"
                className="min-w-[180px] flex-1 rounded-md border border-slate-300 px-3 py-1.5 font-mono text-sm focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
              />
              <Button disabled={testing || !host.trim()} onClick={() => void runTest()}>
                <Icon name="check" size={14} />
                {testing ? '测试中…' : '测试连接'}
              </Button>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {KNOWN_SSH_PLATFORMS.map((p) => (
                <button
                  key={p.host}
                  type="button"
                  onClick={() => {
                    setHost(p.host);
                    setTestResult(null);
                  }}
                  className={`cursor-pointer rounded-full px-2.5 py-0.5 font-mono text-xs ${
                    host.toLowerCase() === p.host
                      ? 'bg-slate-800 text-white'
                      : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
                  }`}
                >
                  {p.host}
                </button>
              ))}
            </div>
            {testResult && (
              <Notice tone={testResult.ok ? 'info' : 'error'}>
                {testResult.ok ? `已连通 ${testResult.host}：${testResult.message}` : `${testResult.host} 尚未通过：${testResult.message}`}
              </Notice>
            )}
          </div>
        </div>
      )}
      <div className="mt-5 flex justify-end gap-2">
        {onRetry && (
          <Button
            variant={testResult?.ok ? 'primary' : 'secondary'}
            onClick={() => {
              onRetry();
              onClose();
            }}
          >
            {repoName ? `重试 clone ${repoName}` : '重试 clone'}
          </Button>
        )}
        <Button variant={!onRetry || !testResult?.ok ? 'primary' : 'secondary'} onClick={onClose}>
          关闭
        </Button>
      </div>
    </Modal>
  );
}
