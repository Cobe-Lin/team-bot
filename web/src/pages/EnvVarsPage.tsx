/**
 * @fileoverview Encrypted environment variables. Values are write-only.
 */
import {useState} from 'react';
import type {FormEvent} from 'react';

import {useAuth} from '../auth';
import {Badge, Button, Card, EmptyState, Loading, Modal, Notice, PageHeader, Select, TextInput, Toggle} from '../components/ui';
import {useApi} from '../hooks';
import type {EnvVar, Project} from '../types';

const SENSITIVE_HINT = /PASSWORD|PASSWD|SECRET|TOKEN|PRIVATE|SSH|CREDENTIAL|KEY/i;

/** Lists the user's variables grouped by scope. */
export function EnvVarsPage() {
  const {authed} = useAuth();
  const vars = useApi<EnvVar[]>('/api/env-vars');
  const projects = useApi<Project[]>('/api/projects');
  const [editing, setEditing] = useState<Partial<EnvVar> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const projectName = (id: number | null) => projects.data?.find((p) => p.id === id)?.name ?? `项目 #${id}`;

  async function remove(v: EnvVar) {
    if (!confirm(`删除变量 ${v.name}？绑定它的 bot 将无法再读取。`)) return;
    try {
      await authed(`/api/env-vars/${v.id}`, {method: 'DELETE'});
      vars.reload();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  return (
    <section>
      <PageHeader
        title="环境变量"
        subtitle="加密存储。普通变量注入 bot 进程；敏感变量只能经确认后由 bot 通过 get_secret 读取。"
        actions={<Button variant="primary" onClick={() => setEditing({})}>新建变量</Button>}
      />
      <Notice tone="error">{error ?? vars.error}</Notice>
      {vars.data === undefined ? (
        <Loading />
      ) : vars.data.length === 0 ? (
        <EmptyState title="还没有环境变量">例如 GITHUB_TOKEN、DATABASE_URL。</EmptyState>
      ) : (
        <Card>
          <ul className="divide-y divide-slate-100">
            {vars.data.map((v) => (
              <li key={v.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 py-3">
                <code className="font-mono text-sm font-semibold text-slate-900">{v.name}</code>
                <span className="font-mono text-sm text-slate-400">{v.masked_value}</span>
                {v.sensitive && <Badge tone="red">敏感</Badge>}
                <Badge tone={v.scope === 'user' ? 'slate' : 'indigo'}>{v.scope === 'user' ? '用户全局' : projectName(v.project_id)}</Badge>
                <span className="min-w-0 flex-1 truncate text-sm text-slate-500">{v.description}</span>
                <span className="flex gap-1">
                  <Button size="sm" variant="ghost" onClick={() => setEditing(v)}>编辑</Button>
                  <Button size="sm" variant="ghost" onClick={() => remove(v)}>删除</Button>
                </span>
              </li>
            ))}
          </ul>
        </Card>
      )}
      {editing && (
        <EnvVarEditor
          initial={editing}
          projects={projects.data ?? []}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            vars.reload();
          }}
        />
      )}
    </section>
  );
}

/** Create or update form; the existing value is never shown. */
function EnvVarEditor({
  initial,
  projects,
  onClose,
  onSaved,
}: {
  initial: Partial<EnvVar>;
  projects: Project[];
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
  const [projectId, setProjectId] = useState(initial.project_id ? String(initial.project_id) : '');
  const [error, setError] = useState<string | null>(null);

  function onName(v: string) {
    setName(v);
    if (!touchedSensitive) setSensitive(SENSITIVE_HINT.test(v));
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    try {
      if (isNew) {
        await authed('/api/env-vars', {
          body: {name, value, sensitive, description, project_id: projectId ? Number(projectId) : null},
        });
      } else {
        await authed(`/api/env-vars/${initial.id}`, {
          method: 'PATCH',
          body: {sensitive, description, ...(value ? {value} : {})},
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
        {isNew && (
          <Select
            label="作用域"
            value={projectId}
            onChange={(e) => setProjectId(e.target.value)}
            options={[{value: '', label: '用户全局'}, ...projects.map((p) => ({value: String(p.id), label: `项目：${p.name}`}))]}
          />
        )}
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
