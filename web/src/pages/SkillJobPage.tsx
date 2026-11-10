/**
 * @fileoverview Progress and draft review for one skill-creator job.
 */
import {useEffect, useState} from 'react';
import type {FormEvent} from 'react';
import {Link, useNavigate, useParams} from 'react-router';

import {useAuth} from '../auth';
import {CategoryPicker, DEFAULT_CATEGORY} from '../components/CategoryPicker';
import {FileBrowser} from '../components/FileBrowser';
import {Icon} from '../components/icons';
import {Badge, Button, Card, Loading, Notice, Select} from '../components/ui';
import {useApi} from '../hooks';
import type {Extension, FileContent, SkillJobDetail} from '../types';
import {encodePath} from './ExtensionDetailPage';
import {JOB_STATUS} from './ExtensionsPage';

/** How often to poll a queued or running job, in ms. */
const POLL_MS = 2000;

/** Shows a job's log, then lets the user edit and save or discard the draft. */
export function SkillJobPage() {
  const {id} = useParams();
  const {authed} = useAuth();
  const navigate = useNavigate();
  const job = useApi<SkillJobDetail>(`/api/skill-jobs/${id}`);
  const [error, setError] = useState<string | null>(null);
  const base = `/api/skill-jobs/${id}`;
  const active = job.data?.status === 'queued' || job.data?.status === 'running';
  const {reload} = job;

  useEffect(() => {
    if (!active) return;
    const timer = setInterval(reload, POLL_MS);
    return () => clearInterval(timer);
  }, [active, reload]);

  async function discard() {
    if (!confirm(active ? '取消这个创建任务？' : '丢弃这个草稿？')) return;
    try {
      await authed(base, {method: 'DELETE'});
      navigate('/skills?tab=jobs');
    } catch (e) {
      setError((e as Error).message);
    }
  }

  if (job.data === undefined) {
    return job.error ? <Notice tone="error">{job.error}</Notice> : <Loading />;
  }
  const j = job.data;
  const status = JOB_STATUS[j.status];

  return (
    <section>
      <Link to="/skills?tab=jobs" className="mb-3 inline-flex cursor-pointer items-center gap-1 text-sm text-slate-600 hover:text-slate-900">
        <Icon name="back" size={16} />
        创建任务
      </Link>
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="mb-1 flex items-center gap-2">
            <Badge tone={status.tone}>{status.label}</Badge>
            <span className="text-xs text-slate-500">{new Date(j.created_at).toLocaleString()}</span>
          </div>
          <h1 className="text-xl font-semibold text-slate-900">创建 Skill</h1>
          <p className="mt-1 text-sm break-words whitespace-pre-wrap text-slate-700">{j.prompt}</p>
        </div>
        {j.status !== 'accepted' && (
          <Button variant="ghost" onClick={() => void discard()}>
            {active ? '取消任务' : '丢弃'}
          </Button>
        )}
      </div>
      <Notice tone="error">{error ?? j.error}</Notice>
      {active && (
        <Notice tone="info">skill-creator 正在后台生成，可以离开此页，稍后在「创建任务」里查看。</Notice>
      )}
      {j.status === 'accepted' && j.extension_id !== null && (
        <Notice tone="info">
          已保存为 skill。{' '}
          <Link to={`/skills/${j.extension_id}`} className="cursor-pointer underline">
            查看
          </Link>
        </Notice>
      )}
      {j.status === 'done' && (
        <>
          <AcceptForm jobId={j.id} />
          <Card className="mb-4 p-3 sm:p-4">
            <FileBrowser
              files={j.files}
              load={(p) => authed<FileContent>(`${base}/files/${encodePath(p)}`)}
              save={async (p, content) => {
                await authed(`${base}/files/${encodePath(p)}`, {method: 'PUT', body: {content}});
              }}
              onChanged={reload}
            />
          </Card>
        </>
      )}
      {j.log && (
        <details open={active || j.status === 'failed'} className="rounded-xl border border-slate-200 bg-white">
          <summary className="cursor-pointer px-4 py-2 text-sm font-medium text-slate-700">运行日志</summary>
          <pre className="max-h-96 overflow-auto border-t border-slate-200 p-4 font-mono text-xs whitespace-pre-wrap text-slate-700">{j.log}</pre>
        </details>
      )}
    </section>
  );
}

/** Saves the draft as a skill with a category and visibility. */
function AcceptForm({jobId}: {jobId: number}) {
  const {authed} = useAuth();
  const navigate = useNavigate();
  const [category, setCategory] = useState('');
  const [visibility, setVisibility] = useState('private');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const ext = await authed<Extension>(`/api/skill-jobs/${jobId}/accept`, {body: {category: category.trim() || DEFAULT_CATEGORY, visibility}});
      navigate(`/skills/${ext.id}`);
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  }

  return (
    <Card className="mb-4 p-4">
      <form onSubmit={submit}>
        <p className="mb-3 text-sm text-slate-600">草稿已生成。检查并按需修改下面的文件，然后保存为你的 skill。</p>
        <Notice tone="error">{error}</Notice>
        <CategoryPicker value={category} onChange={setCategory} />
        <div className="grid gap-x-3 sm:grid-cols-2">
          <Select
            label="可见性"
            value={visibility}
            onChange={(e) => setVisibility(e.target.value)}
            options={[
              {value: 'private', label: '私有'},
              {value: 'public', label: '公开到市场'},
            ]}
          />
        </div>
        <div className="flex justify-end">
          <Button type="submit" variant="primary" disabled={busy}>
            保存为 Skill
          </Button>
        </div>
      </form>
    </Card>
  );
}
