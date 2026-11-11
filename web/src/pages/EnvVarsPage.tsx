/**
 * @fileoverview Encrypted environment variables. Values are write-only.
 */
import {useMemo, useState} from 'react';
import type {FormEvent, ReactNode} from 'react';
import {useSearchParams} from 'react-router';

import {useAuth} from '../auth';
import {envGroupsOf} from '../components/EnvBindingPicker';
import {Icon} from '../components/icons';
import {Badge, Button, Card, EmptyState, Loading, Modal, Notice, PageHeader, SearchField, Segmented, Select, TextArea, TextInput, Toggle} from '../components/ui';
import {parseDotenv} from '../dotenv';
import {useApi} from '../hooks';
import type {EnvVar, Project} from '../types';

const SENSITIVE_HINT = /PASSWORD|PASSWD|PWD|SECRET|TOKEN|PRIVATE|SSH|CREDENTIAL|KEY/i;

/** Guesses from a name whether a variable should be sensitive. */
export function looksSensitive(name: string): boolean {
  return SENSITIVE_HINT.test(name);
}

/** The import preview: sensitive values are hidden, others shown as is. */
function mask(value: string, sensitive: boolean): string {
  if (!value) return '(空)';
  return sensitive ? '••••••' : value;
}

type Section = {group: string; vars: EnvVar[]};

/** Folds one scope's variables into groups, ungrouped last. */
function sections(vars: EnvVar[]): Section[] {
  const map = new Map<string, Section>();
  for (const v of vars) {
    if (!map.has(v.group)) map.set(v.group, {group: v.group, vars: []});
    map.get(v.group)!.vars.push(v);
  }
  return [...map.values()].sort((a, b) => Number(!a.group) - Number(!b.group) || a.group.localeCompare(b.group));
}

/** Whether a variable matches the search text (name, description or group). */
function matches(v: EnvVar, q: string): boolean {
  const t = q.trim().toLowerCase();
  return !t || [v.name, v.description, v.group].some((x) => x.toLowerCase().includes(t));
}

type Tab = 'user' | 'project';

/**
 * Lists the user's variables: global ones on one tab, projects on another,
 * where each project opens to its own variables.
 */
export function EnvVarsPage() {
  const {authed} = useAuth();
  const vars = useApi<EnvVar[]>('/api/env-vars');
  const projects = useApi<Project[]>('/api/projects');
  const [search, setSearch] = useSearchParams();
  const [editing, setEditing] = useState<Partial<EnvVar> | null>(null);
  const [importing, setImporting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [q, setQ] = useState('');

  const projectParam = search.get('project');
  const projectId = projectParam && /^\d+$/.test(projectParam) ? Number(projectParam) : null;
  const tab: Tab = projectId !== null || search.get('scope') === 'project' ? 'project' : 'user';
  const go = (next: Record<string, string>) => {
    setQ('');
    setSearch(next);
  };
  const projectName = (id: number | null) => projects.data?.find((p) => p.id === id)?.name ?? `项目 #${id}`;

  const all = vars.data ?? [];
  const globals = all.filter((v) => v.project_id === null);
  const byProject = new Map<number, EnvVar[]>();
  for (const v of all) {
    if (v.project_id !== null) byProject.set(v.project_id, [...(byProject.get(v.project_id) ?? []), v]);
  }

  async function remove(v: EnvVar) {
    if (!confirm(`删除变量 ${v.name}？绑定它的 bot 将无法再读取。`)) return;
    try {
      await authed(`/api/env-vars/${v.id}`, {method: 'DELETE'});
      vars.reload();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const list = (items: EnvVar[], empty: ReactNode) => {
    const shown = items.filter((v) => matches(v, q));
    if (items.length === 0) return empty;
    if (shown.length === 0) return <EmptyState title="没有匹配的变量">换个关键词试试。</EmptyState>;
    return <VarSections vars={shown} onEdit={setEditing} onRemove={(v) => void remove(v)} />;
  };

  let body: ReactNode;
  if (vars.data === undefined) {
    body = <Loading />;
  } else if (projectId !== null) {
    body = list(
      byProject.get(projectId) ?? [],
      <EmptyState title="这个项目还没有环境变量">项目变量只注入在这个项目里工作的 bot。点「新建变量」或「批量粘贴」添加。</EmptyState>,
    );
  } else if (tab === 'user') {
    body = list(
      globals,
      <EmptyState title="还没有全局环境变量">例如 GITHUB_TOKEN、DATABASE_URL。一组数据库配置可以用「批量粘贴」一次导入。</EmptyState>,
    );
  } else {
    body = (
      <ProjectList
        projects={projects.data ?? []}
        byProject={byProject}
        q={q}
        onOpen={(id) => go({project: String(id)})}
      />
    );
  }

  return (
    <section>
      {projectId !== null && (
        <button
          type="button"
          onClick={() => go({scope: 'project'})}
          className="mb-3 inline-flex cursor-pointer items-center gap-1 text-sm text-slate-600 hover:text-slate-900"
        >
          <Icon name="back" size={14} />
          项目环境变量
        </button>
      )}
      <PageHeader
        title={projectId !== null ? projectName(projectId) : '环境变量'}
        subtitle={
          projectId !== null
            ? '项目变量只注入在这个项目里工作的 bot，同名时覆盖全局变量。'
            : '加密存储。普通变量注入 bot 进程；敏感变量只能经确认后由 bot 通过 get_secret 读取。'
        }
        actions={
          <>
            <Button onClick={() => setImporting(true)}>
              <Icon name="upload" size={16} />
              批量粘贴
            </Button>
            <Button variant="primary" onClick={() => setEditing({project_id: projectId})}>新建变量</Button>
          </>
        }
      />
      <div className="mb-4 flex flex-wrap items-center gap-2">
        {projectId === null && (
          <Segmented
            label="作用域"
            options={[
              {id: 'user', label: `全局 ${globals.length}`},
              {id: 'project', label: `项目 ${all.length - globals.length}`},
            ]}
            value={tab}
            onChange={(t) => go(t === 'project' ? {scope: 'project'} : {})}
          />
        )}
        <SearchField
          label={tab === 'project' && projectId === null ? '搜索项目或变量' : '搜索变量名、说明或分组'}
          value={q}
          onChange={(e) => setQ(e.target.value)}
          className="flex-1 basis-48 sm:max-w-xs"
        />
      </div>
      <Notice tone="error">{error ?? vars.error}</Notice>
      {body}
      {editing && (
        <EnvVarEditor
          initial={editing}
          projects={projects.data ?? []}
          vars={all}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            vars.reload();
          }}
        />
      )}
      {importing && (
        <BulkImport
          projects={projects.data ?? []}
          vars={all}
          defaultProject={projectId}
          onClose={() => setImporting(false)}
          onImported={() => vars.reload()}
        />
      )}
    </section>
  );
}

/** One scope's variables folded by group. */
function VarSections({vars, onEdit, onRemove}: {vars: EnvVar[]; onEdit(v: EnvVar): void; onRemove(v: EnvVar): void}) {
  const [folded, setFolded] = useState<Set<string>>(new Set());
  const fold = (key: string) =>
    setFolded((s) => {
      const next = new Set(s);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  return (
    <div className="space-y-4">
      {sections(vars).map((sec) => {
        const open = !folded.has(sec.group);
        return (
          <Card key={sec.group}>
            <button
              type="button"
              onClick={() => fold(sec.group)}
              aria-expanded={open}
              className="flex w-full cursor-pointer flex-wrap items-center gap-2 rounded-t-xl px-4 py-2.5 text-left hover:bg-slate-50"
            >
              <Icon name="chevron" size={16} className={`shrink-0 text-slate-500 transition-transform ${open ? 'rotate-90' : ''}`} />
              <span className="font-medium text-slate-900">{sec.group || '未分组'}</span>
              <span className="text-xs text-slate-600">{sec.vars.length} 个</span>
            </button>
            {open && (
              <ul className="divide-y divide-slate-100 border-t border-slate-100">
                {sec.vars.map((v) => (
                  <li key={v.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 py-3">
                    <code className="break-all font-mono text-sm font-semibold text-slate-900">{v.name}</code>
                    {v.value === null ? (
                      <span className="font-mono text-sm text-slate-500">{v.masked_value}</span>
                    ) : (
                      <span className="max-w-full truncate font-mono text-sm text-slate-700 sm:max-w-md" title={v.value}>
                        {v.value || '(空)'}
                      </span>
                    )}
                    {v.sensitive && <Badge tone="red">敏感</Badge>}
                    <span className="min-w-0 flex-1 truncate text-sm text-slate-600">{v.description}</span>
                    <span className="flex gap-1">
                      <Button size="sm" variant="ghost" onClick={() => onEdit(v)}>编辑</Button>
                      <Button size="sm" variant="ghost" onClick={() => onRemove(v)}>删除</Button>
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        );
      })}
    </div>
  );
}

/** Projects as cards with their variable counts; projects with variables first. */
function ProjectList({
  projects,
  byProject,
  q,
  onOpen,
}: {
  projects: Project[];
  byProject: Map<number, EnvVar[]>;
  q: string;
  onOpen(id: number): void;
}) {
  const known = new Map(projects.map((p) => [p.id, p.name]));
  // Variables of a project the user can no longer list still show up.
  for (const id of byProject.keys()) if (!known.has(id)) known.set(id, `项目 #${id}`);
  const t = q.trim().toLowerCase();
  const rows = [...known.entries()]
    .map(([id, name]) => ({id, name, vars: byProject.get(id) ?? []}))
    .filter((r) => !t || r.name.toLowerCase().includes(t) || r.vars.some((v) => matches(v, t)))
    .sort((a, b) => Number(!a.vars.length) - Number(!b.vars.length) || a.name.localeCompare(b.name));
  if (known.size === 0) return <EmptyState title="还没有项目">先在「项目」页创建项目，再给它配置专用的环境变量。</EmptyState>;
  if (rows.length === 0) return <EmptyState title="没有匹配的项目">换个关键词试试。</EmptyState>;
  return (
    <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
      {rows.map((r) => {
        const groups = new Set(r.vars.map((v) => v.group).filter(Boolean)).size;
        const secret = r.vars.filter((v) => v.sensitive).length;
        return (
          <li key={r.id}>
            <button
              type="button"
              onClick={() => onOpen(r.id)}
              aria-label={`${r.name}，${r.vars.length} 个变量`}
              className="flex w-full cursor-pointer items-center gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3 text-left shadow-sm transition hover:border-indigo-300 hover:bg-slate-50"
            >
              <Icon name="folder" size={18} className="shrink-0 text-slate-500" />
              <span className="min-w-0 flex-1">
                <span className="block truncate font-medium text-slate-900">{r.name}</span>
                <span className="mt-0.5 block text-xs text-slate-600">
                  {r.vars.length ? `${r.vars.length} 个变量` : '暂无变量'}
                  {groups > 0 && ` · ${groups} 个分组`}
                  {secret > 0 && ` · ${secret} 个敏感`}
                </span>
              </span>
              <Icon name="chevron" size={16} className="shrink-0 text-slate-400" />
            </button>
          </li>
        );
      })}
    </ul>
  );
}

function scopeOptions(projects: Project[]) {
  return [{value: '', label: '用户全局'}, ...projects.map((p) => ({value: String(p.id), label: `项目：${p.name}`}))];
}

/** Group name input that suggests the groups already used in `scope`. */
function GroupInput({value, onChange, vars, scope, id}: {value: string; onChange(v: string): void; vars: EnvVar[]; scope: string; id: string}) {
  const names = envGroupsOf(vars.filter((v) => String(v.project_id ?? '') === scope));
  return (
    <>
      <TextInput
        label="分组"
        list={id}
        maxLength={64}
        placeholder="例如：订单库-生产（可留空）"
        hint="同组变量可在 bot 和群聊里整组勾选，之后加入该组的变量会自动带上。"
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
      <datalist id={id}>
        {names.map((n) => (
          <option key={n} value={n} />
        ))}
      </datalist>
    </>
  );
}

/** Create or update form; only a non-sensitive variable's value is prefilled. */
function EnvVarEditor({
  initial,
  projects,
  vars,
  onClose,
  onSaved,
}: {
  initial: Partial<EnvVar>;
  projects: Project[];
  vars: EnvVar[];
  onClose(): void;
  onSaved(): void;
}) {
  const {authed} = useAuth();
  const isNew = initial.id === undefined;
  const [name, setName] = useState(initial.name ?? '');
  const [value, setValue] = useState(initial.value ?? '');
  const [sensitive, setSensitive] = useState(initial.sensitive ?? false);
  const [touchedSensitive, setTouchedSensitive] = useState(!isNew);
  const [description, setDescription] = useState(initial.description ?? '');
  const [group, setGroup] = useState(initial.group ?? '');
  const [projectId, setProjectId] = useState(initial.project_id ? String(initial.project_id) : '');
  const [error, setError] = useState<string | null>(null);

  function onName(v: string) {
    setName(v);
    if (!touchedSensitive) setSensitive(looksSensitive(v));
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    try {
      if (isNew) {
        await authed('/api/env-vars', {
          body: {name, value, sensitive, description, group, project_id: projectId ? Number(projectId) : null},
        });
      } else {
        await authed(`/api/env-vars/${initial.id}`, {
          method: 'PATCH',
          body: {sensitive, description, group, ...(value && value !== initial.value ? {value} : {})},
        });
      }
      onSaved();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  return (
    <Modal open title={isNew ? '新建环境变量' : `编辑 ${initial.name}`} onClose={onClose}>
      <form onSubmit={submit}>
        <Notice tone="error">{error}</Notice>
        {isNew && (
          <TextInput
            label="名称"
            required
            pattern="[A-Za-z_][A-Za-z0-9_]*"
            placeholder="GITHUB_TOKEN"
            value={name}
            onChange={(e) => onName(e.target.value)}
            hint="字母、数字、下划线，不能以数字开头"
          />
        )}
        <TextInput
          label="值"
          type={sensitive ? 'password' : 'text'}
          autoComplete="off"
          required={isNew}
          placeholder={isNew ? '' : '留空则保持不变'}
          value={value}
          onChange={(e) => setValue(e.target.value)}
        />
        {isNew && <Select label="作用域" value={projectId} onChange={(e) => setProjectId(e.target.value)} options={scopeOptions(projects)} />}
        <GroupInput id="env-group-edit" value={group} onChange={setGroup} vars={vars} scope={isNew ? projectId : String(initial.project_id ?? '')} />
        <TextInput label="说明" maxLength={500} value={description} onChange={(e) => setDescription(e.target.value)} />
        <Toggle
          label="敏感变量"
          hint="不注入 bot 进程；bot 读取时需要真人确认（数据库密码、SSH 密钥、平台账号建议勾选）"
          checked={sensitive}
          onChange={(v) => {
            setTouchedSensitive(true);
            setSensitive(v);
          }}
        />
        <div className="flex justify-end gap-2">
          <Button onClick={onClose}>取消</Button>
          <Button type="submit" variant="primary">保存</Button>
        </div>
      </form>
    </Modal>
  );
}

const EXAMPLE = `# 订单库（生产）
DB_HOST=10.0.0.12
DB_PORT=5432
DB_NAME=orders
DB_USER=readonly
DB_PASSWORD="p@ss word"`;

/**
 * Imports pasted `.env` text. It is parsed in the browser; only the rows the
 * user confirms are sent, all into one scope and optional group.
 */
function BulkImport({
  projects,
  vars,
  defaultProject = null,
  onClose,
  onImported,
}: {
  projects: Project[];
  vars: EnvVar[];
  defaultProject?: number | null;
  onClose(): void;
  onImported(): void;
}) {
  const {authed} = useAuth();
  const [text, setText] = useState('');
  const [projectId, setProjectId] = useState(defaultProject ? String(defaultProject) : '');
  const [group, setGroup] = useState('');
  const [overwrite, setOverwrite] = useState(false);
  /** Per-name sensitive overrides; otherwise guessed from the name. */
  const [sensitiveOverride, setSensitiveOverride] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<{created: string[]; updated: string[]; skipped: string[]} | null>(null);
  type BulkResult = {created: EnvVar[]; updated: EnvVar[]; skipped: string[]};

  const parsed = useMemo(() => parseDotenv(text), [text]);
  const existing = useMemo(
    () => new Set(vars.filter((v) => String(v.project_id ?? '') === projectId).map((v) => v.name)),
    [vars, projectId],
  );
  const isSensitive = (name: string) => sensitiveOverride[name] ?? looksSensitive(name);
  const clashes = parsed.items.filter((i) => existing.has(i.name)).length;
  const willWrite = parsed.items.length - (overwrite ? 0 : clashes);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const result = await authed<BulkResult>('/api/env-vars/bulk', {
        body: {
          items: parsed.items.map((i) => ({name: i.name, value: i.value, sensitive: isSensitive(i.name)})),
          project_id: projectId ? Number(projectId) : null,
          group,
          overwrite,
        },
      });
      setDone({created: result.created.map((v) => v.name), updated: result.updated.map((v) => v.name), skipped: result.skipped});
      setText('');
      onImported();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (done) {
    return (
      <Modal open title="导入完成" onClose={onClose}>
        <ul className="mb-4 space-y-2 text-sm text-slate-700">
          <li>新建 {done.created.length} 个{done.created.length > 0 && `：${done.created.join('、')}`}</li>
          <li>覆盖 {done.updated.length} 个{done.updated.length > 0 && `：${done.updated.join('、')}`}</li>
          <li>跳过 {done.skipped.length} 个（已存在）{done.skipped.length > 0 && `：${done.skipped.join('、')}`}</li>
        </ul>
        <div className="flex justify-end">
          <Button variant="primary" onClick={onClose}>完成</Button>
        </div>
      </Modal>
    );
  }

  return (
    <Modal open wide title="批量粘贴环境变量" onClose={onClose}>
      <form onSubmit={submit}>
        <Notice tone="error">{error}</Notice>
        <TextArea
          label=".env 内容"
          rows={8}
          spellCheck={false}
          autoComplete="off"
          placeholder={EXAMPLE}
          value={text}
          onChange={(e) => setText(e.target.value)}
          hint="每行 NAME=value，支持 # 注释、export 前缀和引号。只在浏览器里解析，确认后才会加密保存。"
        />
        <div className="grid gap-x-4 sm:grid-cols-2">
          <Select label="作用域" value={projectId} onChange={(e) => setProjectId(e.target.value)} options={scopeOptions(projects)} />
          <GroupInput id="env-group-bulk" value={group} onChange={setGroup} vars={vars} scope={projectId} />
        </div>
        {parsed.invalid.length > 0 && (
          <Notice tone="warning">
            以下行无法识别，将被忽略：
            <ul className="mt-1 font-mono text-xs">
              {parsed.invalid.slice(0, 5).map((l) => (
                <li key={l.line} className="truncate">
                  第 {l.line} 行：{l.text.slice(0, 40)}
                </li>
              ))}
              {parsed.invalid.length > 5 && <li>另有 {parsed.invalid.length - 5} 行</li>}
            </ul>
          </Notice>
        )}
        {parsed.repeated.length > 0 && <Notice tone="warning">重复出现的变量取最后一次的值：{parsed.repeated.join('、')}</Notice>}
        {parsed.items.length > 0 && (
          <div className="mb-4 overflow-x-auto rounded-lg border border-slate-200">
            <table className="w-full text-sm">
              <thead className="bg-slate-50 text-left text-xs text-slate-600">
                <tr>
                  <th className="px-3 py-2 font-medium">名称</th>
                  <th className="px-3 py-2 font-medium">值</th>
                  <th className="px-3 py-2 font-medium">敏感</th>
                  <th className="px-3 py-2 font-medium">状态</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {parsed.items.map((i) => {
                  const clash = existing.has(i.name);
                  return (
                    <tr key={i.name} className={clash && !overwrite ? 'text-slate-500' : 'text-slate-900'}>
                      <td className="break-all px-3 py-2 font-mono">{i.name}</td>
                      <td className="max-w-[8rem] truncate px-3 py-2 font-mono text-slate-600 sm:max-w-[12rem]">{mask(i.value, isSensitive(i.name))}</td>
                      <td className="px-3 py-2">
                        <input
                          type="checkbox"
                          className="size-4 cursor-pointer accent-indigo-600"
                          aria-label={`${i.name} 设为敏感`}
                          checked={isSensitive(i.name)}
                          onChange={(e) => setSensitiveOverride((o) => ({...o, [i.name]: e.target.checked}))}
                        />
                      </td>
                      <td className="px-3 py-2">
                        {clash ? <Badge tone="amber">{overwrite ? '将覆盖' : '已存在'}</Badge> : <Badge tone="emerald">新建</Badge>}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        {clashes > 0 && (
          <Toggle
            label={`覆盖已存在的 ${clashes} 个变量`}
            hint="不勾选则跳过这些变量；覆盖时会替换值、敏感标记，并移入上面的分组。"
            checked={overwrite}
            onChange={setOverwrite}
          />
        )}
        <div className="flex justify-end gap-2">
          <Button onClick={onClose}>取消</Button>
          <Button type="submit" variant="primary" disabled={busy || willWrite === 0}>
            {busy ? '导入中…' : `导入 ${willWrite} 个`}
          </Button>
        </div>
      </form>
    </Modal>
  );
}
