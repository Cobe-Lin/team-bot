/**
 * @fileoverview Projects: quick-create a git-initialised directory, attach
 * local repos, and jump into the project's group chats.
 */
import {useState} from 'react';
import type {FormEvent} from 'react';

import {useAuth} from '../auth';
import {DangerRulesEditor, toDangerConfig, toDangerValue} from '../components/DangerRules';
import {Icon} from '../components/icons';
import {Badge, Button, Card, EmptyState, Loading, Modal, Notice, PageHeader, TextInput} from '../components/ui';
import {useApi} from '../hooks';
import type {Project} from '../types';

/** Lists accessible projects with their repos. */
export function ProjectsPage() {
  const projects = useApi<Project[]>('/api/projects');
  const [creating, setCreating] = useState(false);
  const [addingTo, setAddingTo] = useState<Project | null>(null);
  const [rulesFor, setRulesFor] = useState<Project | null>(null);
  const [error, setError] = useState<string | null>(null);
  const {authed} = useAuth();

  const detach = async (p: Project, repoId: number, name: string) => {
    if (!confirm(`从项目移除 repo「${name}」？磁盘上的文件会保留。`)) return;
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
        subtitle="项目是服务器上的一个目录，可挂多个本地 repo；群聊必须绑定项目。"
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
        <EmptyState title="还没有项目">新建一个项目，会在服务器上创建目录并执行 git init。</EmptyState>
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
                  <li key={r.id} className="flex items-center gap-2 px-4 py-2">
                    <Icon name="terminal" size={16} className="shrink-0 text-slate-500" />
                    <span className="text-sm font-medium">{r.name}</span>
                    {!r.is_git && <Badge tone="amber">非 git</Badge>}
                    <span className="min-w-0 flex-1 truncate font-mono text-xs text-slate-500" title={r.path}>
                      {r.path}
                    </span>
                    {p.is_owner && (
                      <button
                        type="button"
                        aria-label={`移除 repo ${r.name}`}
                        onClick={() => detach(p, r.id, r.name)}
                        className="cursor-pointer rounded p-1 text-slate-500 hover:bg-slate-100 hover:text-slate-800"
                      >
                        <Icon name="close" size={14} />
                      </button>
                    )}
                  </li>
                ))}
                {p.repos.length === 0 && <li className="px-4 py-2 text-sm text-slate-500">还没有 repo</li>}
              </ul>
              {p.is_owner && (
                <div className="px-4 py-2">
                  <Button size="sm" variant="ghost" onClick={() => setAddingTo(p)}>
                    <Icon name="plus" size={14} />
                    添加 repo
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

function ProjectForm({open, onClose, onSaved}: {open: boolean; onClose(): void; onSaved(): void}) {
  const {authed, user} = useAuth();
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [path, setPath] = useState('');
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await authed('/api/projects', {body: {name, description, path: path.trim() || null}});
      setName('');
      setDescription('');
      setPath('');
      onSaved();
    } catch (err) {
      setError((err as Error).message);
    }
  };

  return (
    <Modal open={open} title="新建项目" onClose={onClose}>
      <form onSubmit={submit}>
        <Notice tone="error">{error}</Notice>
        <TextInput label="名称" value={name} onChange={(e) => setName(e.target.value)} required pattern="[A-Za-z0-9][A-Za-z0-9._\-]*" hint="字母、数字、点、下划线或连字符；用作目录名" />
        <TextInput label="描述" value={description} onChange={(e) => setDescription(e.target.value)} />
        <TextInput
          label="已有目录（可选）"
          value={path}
          onChange={(e) => setPath(e.target.value)}
          placeholder="留空则在项目根目录下新建并 git init"
          hint={user?.is_admin ? '管理员可指定服务器上任意已有目录。' : '只能指定项目根目录内的已有目录。'}
        />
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

function RepoForm({project, onClose, onSaved}: {project: Project; onClose(): void; onSaved(): void}) {
  const {authed} = useAuth();
  const [name, setName] = useState('');
  const [path, setPath] = useState('');
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await authed(`/api/projects/${project.id}/repos`, {body: {name, path: path.trim() || null}});
      onSaved();
    } catch (err) {
      setError((err as Error).message);
    }
  };

  return (
    <Modal open title={`添加 repo 到 ${project.name}`} onClose={onClose}>
      <form onSubmit={submit}>
        <Notice tone="error">{error}</Notice>
        <TextInput label="名称" value={name} onChange={(e) => setName(e.target.value)} required />
        <TextInput
          label="路径（可选）"
          value={path}
          onChange={(e) => setPath(e.target.value)}
          placeholder={`留空则新建 ${project.path}/<名称>`}
          hint="相对路径从项目目录算起；也可填写绝对路径。"
        />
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
