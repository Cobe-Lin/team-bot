/**
 * @fileoverview Skill and plugin market: browse, import, and create skills
 * from a description via the built-in skill-creator.
 */
import {useEffect, useState} from 'react';
import type {FormEvent} from 'react';
import {Link, useNavigate, useSearchParams} from 'react-router';

import {useAuth} from '../auth';
import {CategoryPicker, DEFAULT_CATEGORY} from '../components/CategoryPicker';
import {Icon} from '../components/icons';
import {Badge, Button, Card, EmptyState, Loading, Modal, Notice, PageHeader, Select, TextArea, TextInput} from '../components/ui';
import {useApi} from '../hooks';
import type {Extension, ImportPreview, LocalItem, SkillHit, SkillJob} from '../types';

type Tab = 'market' | 'mine' | 'jobs';

const TABS: {id: Tab; label: string}[] = [
  {id: 'market', label: '市场'},
  {id: 'mine', label: '我的'},
  {id: 'jobs', label: '创建任务'},
];

/** Chinese labels for the skill-job states. */
export const JOB_STATUS: Record<SkillJob['status'], {label: string; tone: 'slate' | 'amber' | 'emerald' | 'red' | 'indigo'}> = {
  queued: {label: '排队中', tone: 'slate'},
  running: {label: '生成中', tone: 'amber'},
  done: {label: '待确认', tone: 'indigo'},
  failed: {label: '失败', tone: 'red'},
  accepted: {label: '已保存', tone: 'emerald'},
};

/** Explains what the import notes mean. */
export const NOTE_TEXT: Record<string, string> = {
  hooks_removed: '插件里的 hooks 已被移除：平台不运行插件 hooks。',
  has_mcp: '插件自带 MCP 服务器，挂载它的 bot 会自动启动这些服务器，不经过审批。',
};

const VISIBILITY_OPTIONS = [
  {value: 'private', label: '私有'},
  {value: 'public', label: '公开到市场'},
];

/** Kind badge: skills are slate, plugins indigo. */
export function KindBadge({kind}: {kind: Extension['kind']}) {
  return <Badge tone={kind === 'plugin' ? 'indigo' : 'slate'}>{kind === 'plugin' ? '插件' : 'Skill'}</Badge>;
}

/** Lists extensions and skill-creator jobs. */
export function ExtensionsPage() {
  const {user, authed} = useAuth();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const tab = (TABS.find((t) => t.id === params.get('tab'))?.id ?? 'market') as Tab;
  const [kind, setKind] = useState('');
  const [category, setCategory] = useState('');
  const [q, setQ] = useState('');
  const query = new URLSearchParams({scope: tab === 'mine' ? 'mine' : 'market'});
  if (kind) query.set('kind', kind);
  if (category) query.set('category', category);
  if (q) query.set('q', q);
  const extensions = useApi<Extension[]>(tab === 'jobs' ? null : `/api/extensions?${query}`);
  const categories = useApi<string[]>('/api/extensions/categories');
  const jobs = useApi<SkillJob[]>(tab === 'jobs' ? '/api/skill-jobs' : null);
  const [importing, setImporting] = useState(false);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function act(fn: () => Promise<unknown>) {
    setError(null);
    try {
      await fn();
      extensions.reload();
      categories.reload();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  return (
    <section>
      <PageHeader
        title="Skill 与插件"
        subtitle="在 bot 设置里挂载 skill 和插件，扩展它的能力。"
        actions={
          <>
            <Button onClick={() => setImporting(true)}>
              <Icon name="upload" size={16} />
              导入
            </Button>
            <Button variant="primary" onClick={() => setCreating(true)}>
              <Icon name="sparkles" size={16} />
              描述需求创建
            </Button>
          </>
        }
      />
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <div role="tablist" className="inline-flex rounded-lg bg-slate-100 p-0.5">
          {TABS.map((t) => (
            <button
              key={t.id}
              role="tab"
              aria-selected={tab === t.id}
              onClick={() => setParams(t.id === 'market' ? {} : {tab: t.id}, {replace: true})}
              className={`cursor-pointer rounded-md px-3 py-1 text-sm ${tab === t.id ? 'bg-white font-medium shadow-sm' : 'text-slate-600'}`}
            >
              {t.label}
            </button>
          ))}
        </div>
        {tab !== 'jobs' && (
          <>
            <select
              aria-label="类型"
              value={kind}
              onChange={(e) => setKind(e.target.value)}
              className="cursor-pointer rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-sm"
            >
              <option value="">全部类型</option>
              <option value="skill">Skill</option>
              <option value="plugin">插件</option>
            </select>
            <select
              aria-label="分类"
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              className="cursor-pointer rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-sm"
            >
              <option value="">全部分类</option>
              {categories.data?.map((c) => (
                <option key={c}>{c}</option>
              ))}
            </select>
            <input
              type="search"
              aria-label="搜索"
              placeholder="搜索名称或描述"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              className="min-w-0 flex-1 basis-40 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
            />
          </>
        )}
      </div>
      <Notice tone="error">{error ?? (tab === 'jobs' ? jobs.error : extensions.error)}</Notice>
      {tab === 'jobs' ? (
        <JobList jobs={jobs.data} />
      ) : extensions.data === undefined ? (
        <Loading />
      ) : extensions.data.length === 0 ? (
        <EmptyState title={tab === 'mine' ? '还没有自己的 skill 或插件' : '市场里没有匹配的条目'}>
          导入一个 skill，或者描述需求让 skill-creator 帮你写。
        </EmptyState>
      ) : (
        <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {extensions.data.map((x) => (
            <li key={x.id}>
              <Card className="flex h-full flex-col p-4">
                <Link to={`/skills/${x.id}`} className="block cursor-pointer text-left">
                  <div className="mb-1 flex flex-wrap items-center gap-1.5">
                    <KindBadge kind={x.kind} />
                    {x.category && <Badge>{x.category}</Badge>}
                    {x.is_preset && <Badge tone="amber">内置</Badge>}
                    {x.owner_id === user?.id && (
                      <Badge tone={x.visibility === 'public' ? 'emerald' : 'slate'}>{x.visibility === 'public' ? '公开' : '私有'}</Badge>
                    )}
                  </div>
                  <h3 className="font-medium text-slate-900">{x.title || x.name}</h3>
                  <p className="font-mono text-xs text-slate-500">{x.name}</p>
                  <p className="mt-1 line-clamp-2 text-sm text-slate-600">{x.description}</p>
                </Link>
                <div className="mt-auto flex items-center justify-between pt-3 text-xs text-slate-500">
                  <span>{x.is_preset ? '内置' : x.owner_name}</span>
                  <span className="flex gap-1">
                    {x.owner_id === user?.id ? (
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() =>
                          confirm(`删除「${x.title || x.name}」？已挂载它的 bot 会自动卸载。`) &&
                          act(() => authed(`/api/extensions/${x.id}`, {method: 'DELETE'}))
                        }
                      >
                        删除
                      </Button>
                    ) : (
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() =>
                          act(async () => {
                            const copy = await authed<Extension>(`/api/extensions/${x.id}/fork`, {method: 'POST'});
                            navigate(`/skills/${copy.id}`);
                          })
                        }
                      >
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
      {importing && <ImportModal onClose={() => setImporting(false)} />}
      {creating && <CreateModal onClose={() => setCreating(false)} />}
    </section>
  );
}

function JobList({jobs}: {jobs: SkillJob[] | undefined}) {
  if (jobs === undefined) return <Loading />;
  if (jobs.length === 0) return <EmptyState title="还没有创建任务">点击「描述需求创建」，让 skill-creator 帮你写一个 skill。</EmptyState>;
  return (
    <ul className="space-y-2">
      {jobs.map((j) => (
        <li key={j.id}>
          <Link to={`/skills/jobs/${j.id}`} className="block cursor-pointer">
            <Card className="flex items-center gap-3 p-3 hover:border-slate-300">
              <Badge tone={JOB_STATUS[j.status].tone}>{JOB_STATUS[j.status].label}</Badge>
              <span className="min-w-0 flex-1 truncate text-sm text-slate-800">{j.prompt}</span>
              <span className="hidden shrink-0 text-xs text-slate-500 sm:inline">{new Date(j.created_at).toLocaleString()}</span>
            </Card>
          </Link>
        </li>
      ))}
    </ul>
  );
}

type ImportMode = 'upload' | 'search' | 'github' | 'paste' | 'local';

/** Stable key of a local framework item. */
const localKey = (i: LocalItem) => `${i.source}/${i.kind}/${i.name}`;

/**
 * Imports a skill or plugin from a zip, GitHub or npm (a URL, `owner/repo@skill`,
 * a pasted `npx skills add` / `npm i` command or an npm package name; always
 * previewed first, never installed or run), pasted
 * SKILL.md, or (admins only) the agent frameworks on the server host. The
 * search tab finds open-source skills on skills.sh and previews one.
 */
function ImportModal({onClose}: {onClose(): void}) {
  const {authed, user} = useAuth();
  const navigate = useNavigate();
  const [mode, setMode] = useState<ImportMode>('upload');
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [localItems, setLocalItems] = useState<LocalItem[]>([]);
  const [file, setFile] = useState<File | null>(null);
  const [url, setUrl] = useState('');
  const [content, setContent] = useState('');
  const [categoryInput, setCategory] = useState('');
  const [visibility, setVisibility] = useState('private');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<Extension | null>(null);
  const [preview, setPreview] = useState<ImportPreview | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const previewReady = mode === 'github' && !!preview?.url;

  /** Fetches what importing `source` would add; nothing is saved. */
  async function runPreview(source: string) {
    setUrl(source);
    setPreview(null);
    setError(null);
    setPreviewing(true);
    try {
      setPreview(await authed<ImportPreview>('/api/extensions/import/preview', {body: {source}}));
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setPreviewing(false);
    }
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (mode === 'search') return;
    if (mode === 'github' && !preview?.url) {
      await runPreview(url.trim());
      return;
    }
    setBusy(true);
    setError(null);
    const category = categoryInput.trim() || DEFAULT_CATEGORY;
    try {
      let ext: Extension;
      if (mode === 'local') {
        const chosen = localItems.filter((i) => picked.has(localKey(i)));
        if (chosen.length === 0) throw new Error('请至少选择一项');
        const failed: string[] = [];
        let last: Extension | null = null;
        for (const i of chosen) {
          try {
            last = await authed<Extension>('/api/extensions/import/local', {
              body: {source: i.source, kind: i.kind, name: i.name, category, visibility},
            });
          } catch (err) {
            failed.push(`${i.name}：${(err as Error).message}`);
          }
        }
        if (failed.length) throw new Error(`以下条目导入失败：${failed.join('；')}`);
        if (chosen.length > 1 || !last) {
          navigate('/skills?tab=mine');
          onClose();
          return;
        }
        ext = last;
      } else if (mode === 'upload') {
        if (!file) throw new Error('请选择文件');
        const form = new FormData();
        form.append('file', file);
        form.append('category', category);
        form.append('visibility', visibility);
        ext = await authed<Extension>('/api/extensions/import/upload', {body: form});
      } else if (mode === 'github') {
        ext = await authed<Extension>('/api/extensions/import/github', {body: {url: preview!.source ?? preview!.url, category, visibility}});
      } else {
        ext = await authed<Extension>('/api/extensions/import/paste', {body: {content, category, visibility}});
      }
      if (ext.notes.length) setResult(ext);
      else navigate(`/skills/${ext.id}`);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (result) {
    return (
      <Modal open title="导入完成" onClose={() => navigate(`/skills/${result.id}`)}>
        {result.notes.map((n) => (
          <Notice key={n} tone="warning">
            {NOTE_TEXT[n] ?? n}
          </Notice>
        ))}
        <div className="flex justify-end">
          <Button variant="primary" onClick={() => navigate(`/skills/${result.id}`)}>
            查看
          </Button>
        </div>
      </Modal>
    );
  }

  return (
    <Modal open title="导入 Skill 或插件" onClose={onClose} wide>
      <form onSubmit={submit}>
        <div role="tablist" className="mb-4 inline-flex max-w-full flex-wrap rounded-lg bg-slate-100 p-0.5">
          {(
            [
              ['upload', '上传文件'],
              ['search', '查找开源'],
              ['github', 'GitHub / npm'],
              ['paste', '粘贴 SKILL.md'],
              ...(user?.is_admin ? ([['local', '本机框架']] as const) : []),
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={mode === id}
              onClick={() => setMode(id)}
              className={`cursor-pointer rounded-md px-3 py-1 text-sm ${mode === id ? 'bg-white font-medium shadow-sm' : 'text-slate-600'}`}
            >
              {label}
            </button>
          ))}
        </div>
        <Notice tone="error">{error}</Notice>
        {mode === 'upload' && (
          <label className="mb-4 block">
            <span className="mb-1 block text-sm font-medium text-slate-700">文件（.zip 或 .skill）</span>
            <input
              type="file"
              accept=".zip,.skill"
              onChange={(e) => setFile(e.target.files?.[0] ?? null)}
              className="block w-full cursor-pointer text-sm text-slate-700 file:mr-3 file:cursor-pointer file:rounded-lg file:border-0 file:bg-slate-100 file:px-3 file:py-1.5 file:text-sm"
            />
            <span className="mt-1 block text-xs text-slate-500">压缩包里包含 SKILL.md（skill）或 .claude-plugin/plugin.json（插件）。</span>
          </label>
        )}
        {mode === 'search' && (
          <SkillSearch
            onPick={(ref) => {
              setMode('github');
              void runPreview(ref);
            }}
          />
        )}
        {mode === 'github' && (
          <>
            <TextInput
              label="来源"
              required
              placeholder="https://github.com/owner/repo、npx skills add owner/repo --skill name 或 npm:包名"
              hint="支持 GitHub 地址、owner/repo@skill、skills.sh 链接、npx skills add 命令，以及 npm 包（npm:包名@版本、@scope/包名、npmjs.com 链接、npx 包名、npm i 包名）。命令只会被解析，不会执行或安装；导入前先预览内容。"
              value={url}
              onChange={(e) => {
                setUrl(e.target.value);
                setPreview(null);
              }}
            />
            {previewing && <Loading />}
            {preview && <PreviewPanel preview={preview} onChoose={(source) => void runPreview(source)} />}
          </>
        )}
        {mode === 'paste' && (
          <TextArea
            label="SKILL.md 内容"
            required
            rows={12}
            placeholder={'---\nname: my-skill\ndescription: 什么时候使用这个 skill\n---\n\n# 使用说明'}
            value={content}
            onChange={(e) => setContent(e.target.value)}
          />
        )}
        {mode === 'local' && <LocalPicker picked={picked} onPick={setPicked} onLoaded={setLocalItems} />}
        {mode !== 'search' && (mode !== 'github' || previewReady) && (
          <>
            <CategoryPicker value={categoryInput} onChange={setCategory} />
            <Select label="可见性" value={visibility} onChange={(e) => setVisibility(e.target.value)} options={VISIBILITY_OPTIONS} />
          </>
        )}
        <div className="flex justify-end gap-2">
          <Button onClick={onClose}>取消</Button>
          {mode !== 'search' && (
            <Button type="submit" variant="primary" disabled={busy || previewing}>
              {busy
                ? '导入中…'
                : mode === 'github'
                  ? previewReady
                    ? '确认导入'
                    : '预览'
                  : mode === 'local' && picked.size > 1
                    ? `导入 ${picked.size} 项`
                    : '导入'}
            </Button>
          )}
        </div>
      </form>
    </Modal>
  );
}

/** Shows what a GitHub import would add, or the skills to choose from. */
function PreviewPanel({preview, onChoose}: {preview: ImportPreview; onChoose(source: string): void}) {
  if (!preview.url) {
    return (
      <div className="mb-4">
        <p className="mb-2 text-sm text-slate-700">
          这个{preview.choices[0]?.source.startsWith('npm:') ? '包' : '仓库'}里有 {preview.choices.length} 个 skill，选择一个预览：
        </p>
        <ul className="max-h-72 divide-y divide-slate-100 overflow-y-auto rounded-lg border border-slate-200">
          {preview.choices.map((c) => (
            <li key={c.path}>
              <button
                type="button"
                onClick={() => onChoose(c.source)}
                className="flex w-full cursor-pointer items-start gap-2 px-3 py-2 text-left hover:bg-slate-50"
              >
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-medium text-slate-900">{c.name}</span>
                  <span className="line-clamp-2 text-xs text-slate-600">{c.description}</span>
                  <span className="block truncate font-mono text-xs text-slate-500">{c.path}</span>
                </span>
                <Icon name="chevron" size={16} className="mt-1 shrink-0 text-slate-400" />
              </button>
            </li>
          ))}
        </ul>
      </div>
    );
  }
  const scripts = preview.files.filter((f) => f.script);
  return (
    <div className="mb-4 space-y-3 rounded-lg border border-slate-200 p-3">
      <div className="flex flex-wrap items-center gap-2">
        {preview.kind && <KindBadge kind={preview.kind} />}
        <span className="font-medium text-slate-900">{preview.name}</span>
      </div>
      {preview.description && <p className="text-sm text-slate-700">{preview.description}</p>}
      <a
        href={preview.url}
        target="_blank"
        rel="noreferrer"
        className="inline-flex max-w-full cursor-pointer items-center gap-1 text-xs text-indigo-700 hover:underline"
      >
        <span className="truncate">{preview.url}</span>
        <Icon name="external" size={12} className="shrink-0" />
      </a>
      <p className="text-xs text-slate-600">
        {preview.registry === 'npm'
          ? `npm 包，已固定到版本 ${preview.version}，导入的就是这里看到的文件。只读取包内文件，不执行安装脚本。`
          : preview.commit
            ? `已固定到提交 ${preview.commit.slice(0, 7)}，导入的就是这里看到的文件。`
            : '仓库没有返回提交号，导入时会重新下载当前版本。'}
      </p>
      {scripts.length > 0 && (
        <Notice tone="warning">
          <span className="inline-flex items-start gap-1.5">
            <Icon name="alert" size={16} className="mt-0.5 shrink-0" />
            <span>包含 {scripts.length} 个脚本文件。挂载后 bot 可能会运行它们，请先确认来源可信。</span>
          </span>
        </Notice>
      )}
      {preview.notes.map((n) => (
        <Notice key={n} tone="warning">
          {NOTE_TEXT[n] ?? n}
        </Notice>
      ))}
      <details>
        <summary className="cursor-pointer text-sm text-slate-700">文件（{preview.files.length}）</summary>
        <ul className="mt-2 max-h-48 overflow-y-auto font-mono text-xs">
          {preview.files.map((f) => (
            <li key={f.path} className={`flex justify-between gap-3 py-0.5 ${f.script ? 'text-amber-800' : 'text-slate-700'}`}>
              <span className="truncate">
                {f.path}
                {f.script && ' · 脚本'}
              </span>
              <span className="shrink-0 text-slate-500">{f.size} B</span>
            </li>
          ))}
        </ul>
      </details>
      {preview.manifest && (
        <details>
          <summary className="cursor-pointer text-sm text-slate-700">{preview.kind === 'plugin' ? 'plugin.json' : 'SKILL.md'}</summary>
          <pre className="mt-2 max-h-72 overflow-auto whitespace-pre-wrap rounded bg-slate-50 p-2 text-xs text-slate-800">{preview.manifest}</pre>
        </details>
      )}
    </div>
  );
}

/** Finds open-source skills on skills.sh from a description in any language. */
function SkillSearch({onPick}: {onPick(ref: string): void}) {
  const {authed} = useAuth();
  const [query, setQuery] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [found, setFound] = useState<{queries: string[]; results: SkillHit[]} | null>(null);

  async function search() {
    if (!query.trim()) return;
    setBusy(true);
    setError(null);
    try {
      setFound(await authed<{queries: string[]; results: SkillHit[]}>('/api/extensions/search', {body: {query: query.trim()}}));
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mb-4">
      <div className="flex items-end gap-2">
        <div className="min-w-0 flex-1">
          <TextInput
            label="想要什么样的 skill"
            placeholder="例如：帮我审查 PR、处理 PDF 表单、React 性能优化"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault();
                void search();
              }
            }}
          />
        </div>
        <Button variant="primary" className="mb-4 shrink-0" onClick={() => void search()} disabled={busy || !query.trim()}>
          <Icon name="search" size={16} />
          {busy ? '搜索中…' : '搜索'}
        </Button>
      </div>
      <p className="-mt-2 mb-3 text-xs text-slate-500">在 skills.sh 开源目录中搜索；中文描述会先由后台助手转成英文关键词。</p>
      <Notice tone="error">{error}</Notice>
      {found && (
        <>
          <p className="mb-2 text-xs text-slate-500">关键词：{found.queries.join('、')}</p>
          {found.results.length === 0 ? (
            <p className="text-sm text-slate-600">没有找到，换个说法试试。</p>
          ) : (
            <ul className="max-h-80 divide-y divide-slate-100 overflow-y-auto rounded-lg border border-slate-200">
              {found.results.map((h) => (
                <li key={h.ref} className="flex flex-wrap items-center gap-2 px-3 py-2">
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-sm font-medium text-slate-900">{h.name}</div>
                    <div className="truncate font-mono text-xs text-slate-500">{h.source}</div>
                  </div>
                  <span className="shrink-0 text-xs text-slate-600">{h.installs.toLocaleString()} 次安装</span>
                  <a
                    href={h.page_url}
                    target="_blank"
                    rel="noreferrer"
                    aria-label={`在 skills.sh 查看 ${h.name}`}
                    className="shrink-0 cursor-pointer rounded p-1 text-slate-500 hover:bg-slate-100 hover:text-slate-800"
                  >
                    <Icon name="external" size={16} />
                  </a>
                  <Button size="sm" onClick={() => onPick(h.ref)}>
                    预览
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </div>
  );
}

/**
 * Lists skills and plugins installed for Claude Code, Codex, opencode and
 * other frameworks on the server host, grouped by framework, for multi-select.
 */
function LocalPicker({
  picked,
  onPick,
  onLoaded,
}: {
  picked: Set<string>;
  onPick(next: Set<string>): void;
  onLoaded(items: LocalItem[]): void;
}) {
  const items = useApi<LocalItem[]>('/api/extensions/local');
  const [q, setQ] = useState('');
  const all = items.data;

  useEffect(() => {
    if (all) onLoaded(all);
  }, [all, onLoaded]);

  if (all === undefined) return items.error ? <Notice tone="error">{items.error}</Notice> : <Loading />;
  if (all.length === 0) {
    return (
      <EmptyState title="没有发现本机 skill">
        会扫描服务器所在机器的 ~/.claude/skills、Claude Code 已安装插件、~/.codex/skills、~/.agents/skills、~/.config/opencode/skills、~/.cursor/skills 和 ~/.gemini/skills。
      </EmptyState>
    );
  }
  const needle = q.trim().toLowerCase();
  const shown = all.filter((i) => !needle || `${i.name} ${i.description}`.toLowerCase().includes(needle));
  const groups = [...new Set(shown.map((i) => i.source_label))];

  function toggle(key: string) {
    const next = new Set(picked);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    onPick(next);
  }

  return (
    <div className="mb-4">
      <p className="mb-2 text-xs text-slate-500">
        来自服务器所在机器上已安装的 agent 框架。导入会复制一份到市场，之后与原文件互不影响；插件的 hooks 会被移除。
      </p>
      <input
        type="search"
        aria-label="搜索本机 skill"
        placeholder="搜索名称或描述"
        value={q}
        onChange={(e) => setQ(e.target.value)}
        className="mb-2 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-base outline-none focus:border-slate-400 focus:ring-2 focus:ring-slate-200 sm:text-sm"
      />
      <div className="max-h-72 overflow-y-auto rounded-xl border border-slate-200">
        {groups.map((g) => (
          <fieldset key={g} className="border-b border-slate-200 last:border-b-0">
            <legend className="sticky top-0 w-full bg-slate-50 px-3 py-1.5 text-xs font-medium text-slate-600">{g}</legend>
            {shown
              .filter((i) => i.source_label === g)
              .map((i) => {
                const key = localKey(i);
                return (
                  <label key={key} className="flex cursor-pointer items-start gap-2 px-3 py-2 hover:bg-slate-50">
                    <input type="checkbox" className="mt-0.5 cursor-pointer" checked={picked.has(key)} onChange={() => toggle(key)} />
                    <span className="min-w-0 flex-1">
                      <span className="flex flex-wrap items-center gap-1.5">
                        <span className="font-mono text-sm break-all text-slate-900">{i.name}</span>
                        {i.kind === 'plugin' && <KindBadge kind="plugin" />}
                        {i.imported_id !== null && <Badge tone="emerald">已导入</Badge>}
                      </span>
                      <span className="line-clamp-2 text-xs text-slate-600">{i.description}</span>
                    </span>
                  </label>
                );
              })}
          </fieldset>
        ))}
        {shown.length === 0 && <p className="p-4 text-center text-sm text-slate-500">没有匹配的条目</p>}
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-3 text-xs">
        <span className="text-slate-500">已选 {picked.size} 项</span>
        {shown.length > 0 && (
          <button type="button" onClick={() => onPick(new Set([...picked, ...shown.filter((i) => i.imported_id === null).map(localKey)]))} className="cursor-pointer text-slate-700 underline hover:text-slate-900">
            全选{needle ? '搜索结果' : ''}中未导入的 {shown.filter((i) => i.imported_id === null).length} 项
          </button>
        )}
        {picked.size > 0 && (
          <button type="button" onClick={() => onPick(new Set())} className="cursor-pointer text-slate-700 underline hover:text-slate-900">
            清空
          </button>
        )}
      </div>
    </div>
  );
}

/** Starts a skill-creator job from a description. */
function CreateModal({onClose}: {onClose(): void}) {
  const {authed} = useAuth();
  const navigate = useNavigate();
  const [prompt, setPrompt] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const job = await authed<SkillJob>('/api/skill-jobs', {body: {prompt}});
      navigate(`/skills/jobs/${job.id}`);
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  }

  return (
    <Modal open title="描述需求创建 Skill" onClose={onClose} wide>
      <form onSubmit={submit}>
        <Notice tone="error">{error}</Notice>
        <p className="mb-3 text-sm text-slate-600">
          系统会在后台调用 skill-creator 按你的描述写一个 skill。完成后你可以检查、修改文件，再决定是否保存。
        </p>
        <TextArea
          label="需求描述"
          required
          rows={8}
          maxLength={4000}
          placeholder="例如：帮我写一个 skill，按公司模板把周报整理成 Markdown 表格，包含本周完成、下周计划和风险三栏。"
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
        />
        <div className="flex justify-end gap-2">
          <Button onClick={onClose}>取消</Button>
          <Button type="submit" variant="primary" disabled={busy || !prompt.trim()}>
            <Icon name="sparkles" size={16} />
            开始创建
          </Button>
        </div>
      </form>
    </Modal>
  );
}
