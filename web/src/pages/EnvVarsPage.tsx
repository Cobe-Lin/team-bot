/**
 * @fileoverview Encrypted environment variables. Values are write-only.
 */
import {useMemo, useState} from 'react';
import type {FormEvent} from 'react';

import {useAuth} from '../auth';
import {envGroupsOf} from '../components/EnvBindingPicker';
import {Icon} from '../components/icons';
import {Badge, Button, Card, EmptyState, Loading, Modal, Notice, PageHeader, Select, TextArea, TextInput, Toggle} from '../components/ui';
import {parseDotenv} from '../dotenv';
import {useApi} from '../hooks';
import type {EnvVar, Project} from '../types';

const SENSITIVE_HINT = /PASSWORD|PASSWD|PWD|SECRET|TOKEN|PRIVATE|SSH|CREDENTIAL|KEY/i;

/** Guesses from a name whether a variable should be sensitive. */
export function looksSensitive(name: string): boolean {
  return SENSITIVE_HINT.test(name);
}

/** Masks a value for the import preview; only non-sensitive values keep their edges. */
function mask(value: string, sensitive: boolean): string {
  if (!value) return '(空)';
  if (sensitive) return '••••••';
  if (value.length <= 6) return '•'.repeat(value.length);
  return `${value.slice(0, 2)}${'•'.repeat(Math.min(8, value.length - 4))}${value.slice(-2)}`;
}

type Section = {key: string; scope: string; group: string; vars: EnvVar[]};

/** Folds variables into scope × group sections, ungrouped last within a scope. */
function sections(vars: EnvVar[], scopeName: (v: EnvVar) => string): Section[] {
  const map = new Map<string, Section>();
  for (const v of vars) {
    const key = `${v.project_id ?? 'user'}|${v.group}`;
    if (!map.has(key)) map.set(key, {key, scope: scopeName(v), group: v.group, vars: []});
    map.get(key)!.vars.push(v);
  }
  return [...map.values()].sort(
    (a, b) =>
      Number(a.scope !== '用户全局') - Number(b.scope !== '用户全局') ||
      a.scope.localeCompare(b.scope) ||
      Number(!a.group) - Number(!b.group) ||
      a.group.localeCompare(b.group),
  );
}

/** Lists the user's variables folded by scope and group. */
export function EnvVarsPage() {
  const {authed} = useAuth();
  const vars = useApi<EnvVar[]>('/api/env-vars');
  const projects = useApi<Project[]>('/api/projects');
  const [editing, setEditing] = useState<Partial<EnvVar> | null>(null);
  const [importing, setImporting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [folded, setFolded] = useState<Set<string>>(new Set());
  const projectName = (id: number | null) => projects.data?.find((p) => p.id === id)?.name ?? `项目 #${id}`;
  const scopeName = (v: EnvVar) => (v.scope === 'user' ? '用户全局' : `项目：${projectName(v.project_id)}`);

  async function remove(v: EnvVar) {
    if (!confirm(`删除变量 ${v.name}？绑定它的 bot 将无法再读取。`)) return;
    try {
      await authed(`/api/env-vars/${v.id}`, {method: 'DELETE'});
      vars.reload();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const fold = (key: string) =>
    setFolded((s) => {
      const next = new Set(s);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });

  return (
    <section>
      <PageHeader
        title="环境变量"
        subtitle="加密存储。普通变量注入 bot 进程；敏感变量只能经确认后由 bot 通过 get_secret 读取。"
        actions={
          <>
            <Button onClick={() => setImporting(true)}>
              <Icon name="upload" size={16} />
              批量粘贴
            </Button>
            <Button variant="primary" onClick={() => setEditing({})}>新建变量</Button>
          </>
        }
      />
      <Notice tone="error">{error ?? vars.error}</Notice>
      {vars.data === undefined ? (
        <Loading />
      ) : vars.data.length === 0 ? (
        <EmptyState title="还没有环境变量">例如 GITHUB_TOKEN、DATABASE_URL。一组数据库配置可以用「批量粘贴」一次导入。</EmptyState>
      ) : (
        <div className="space-y-4">
          {sections(vars.data, scopeName).map((sec) => {
            const open = !folded.has(sec.key);
            return (
              <Card key={sec.key}>
                <button
                  type="button"
                  onClick={() => fold(sec.key)}
                  aria-expanded={open}
                  className="flex w-full cursor-pointer flex-wrap items-center gap-2 rounded-t-xl px-4 py-2.5 text-left hover:bg-slate-50"
                >
                  <Icon name="chevron" size={16} className={`shrink-0 text-slate-500 transition-transform ${open ? 'rotate-90' : ''}`} />
                  <span className="font-medium text-slate-900">{sec.group || '未分组'}</span>
                  <Badge tone={sec.scope === '用户全局' ? 'slate' : 'indigo'}>{sec.scope}</Badge>
                  <span className="text-xs text-slate-600">{sec.vars.length} 个</span>
                </button>
                {open && (
                  <ul className="divide-y divide-slate-100 border-t border-slate-100">
                    {sec.vars.map((v) => (
                      <li key={v.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 py-3">
                        <code className="break-all font-mono text-sm font-semibold text-slate-900">{v.name}</code>
                        <span className="font-mono text-sm text-slate-500">{v.masked_value}</span>
                        {v.sensitive && <Badge tone="red">敏感</Badge>}
                        <span className="min-w-0 flex-1 truncate text-sm text-slate-600">{v.description}</span>
                        <span className="flex gap-1">
                          <Button size="sm" variant="ghost" onClick={() => setEditing(v)}>编辑</Button>
                          <Button size="sm" variant="ghost" onClick={() => remove(v)}>删除</Button>
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
              </Card>
            );
          })}
        </div>
      )}
      {editing && (
        <EnvVarEditor
          initial={editing}
          projects={projects.data ?? []}
          vars={vars.data ?? []}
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
          vars={vars.data ?? []}
          onClose={() => setImporting(false)}
          onImported={() => vars.reload()}
        />
      )}
    </section>
  );
}

/** Scope picker options shared by the editor and the importer. */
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

/** Create or update form; the existing value is never shown. */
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
  const [value, setValue] = useState('');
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
          body: {sensitive, description, group, ...(value ? {value} : {})},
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
          type="password"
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
  onClose,
  onImported,
}: {
  projects: Project[];
  vars: EnvVar[];
  onClose(): void;
  onImported(): void;
}) {
  const {authed} = useAuth();
  const [text, setText] = useState('');
  const [projectId, setProjectId] = useState('');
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
