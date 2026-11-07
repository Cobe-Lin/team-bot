/**
 * @fileoverview A bot's scheduled tasks, shown on its detail page. Tasks are
 * created in chat by asking the bot in one sentence; here viewers see who
 * assigned each task and where its output goes, and assigners can pause,
 * run, edit or delete their own.
 */
import {useState} from 'react';
import type {FormEvent} from 'react';
import {Link} from 'react-router';

import {useAuth} from '../auth';
import {useApi} from '../hooks';
import type {Schedule} from '../types';
import {Icon} from './icons';
import {Badge, Button, Card, Modal, Notice, TextArea, TextInput, Toggle} from './ui';

function formatTime(iso: string | null): string {
  if (!iso) return '—';
  return new Date(iso).toLocaleString('zh-CN', {month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit'});
}

/** Where a task's run output is posted. */
function destination(s: Schedule): string {
  return s.chat_kind === 'group' ? `群聊「${s.chat_title}」` : `${s.owner_name} 与 ${s.bot_name} 的私聊`;
}

/** Lists the tasks of bot `botId` that the viewer may see. */
export function BotSchedules({botId, botName}: {botId: number; botName: string}) {
  const {authed} = useAuth();
  const schedules = useApi<Schedule[]>(`/api/bots/${botId}/schedules`);
  const [editing, setEditing] = useState<Schedule | null>(null);
  const [error, setError] = useState<string | null>(null);

  const act = async (fn: () => Promise<unknown>) => {
    setError(null);
    try {
      await fn();
      schedules.reload();
    } catch (e) {
      setError((e as Error).message);
    }
  };
  const label = (s: Schedule) => s.description || s.instruction;
  const remove = (s: Schedule) => {
    if (!confirm(`删除定时任务「${label(s)}」？`)) return;
    void act(() => authed(`/api/schedules/${s.id}`, {method: 'DELETE'}));
  };

  return (
    <Card className="p-5">
      <h2 className="flex items-center gap-2 font-medium text-slate-900">
        <Icon name="clock" size={16} />
        定时任务
      </h2>
      <p className="mt-0.5 text-sm text-slate-500">
        在群聊或私聊里对 {botName} 说一句话即可安排，例如「每个工作日早上 9 点汇总昨天的提交」。
      </p>
      <Notice tone="error">{error ?? schedules.error}</Notice>
      {schedules.data === undefined ? (
        <p className="mt-4 text-sm text-slate-500">加载中…</p>
      ) : schedules.data.length === 0 ? (
        <p className="mt-4 rounded-xl bg-slate-50 px-4 py-6 text-center text-sm text-slate-500">还没有你可见的定时任务</p>
      ) : (
        <ul className="mt-4 divide-y divide-slate-200">
          {schedules.data.map((s) => (
            <li key={s.id} className="flex flex-col gap-2 py-3 first:pt-0 last:pb-0 sm:flex-row sm:items-start sm:gap-3">
              <div className="w-full min-w-0 sm:flex-1">
                <p className="flex flex-wrap items-center gap-2">
                  <span className="font-medium break-words text-slate-900">{label(s)}</span>
                  {!s.enabled && <Badge>已暂停</Badge>}
                  {s.last_status && s.last_status !== 'ok' && <Badge tone="red">{s.last_status}</Badge>}
                </p>
                <dl className="mt-1.5 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-sm [&>dt]:whitespace-nowrap">
                  <dt className="text-slate-500">指派人</dt>
                  <dd className="text-slate-800">{s.owner_name}</dd>
                  <dt className="text-slate-500">结果发到</dt>
                  <dd className="min-w-0">
                    <Link to={`/chats/${s.chat_id}`} className="cursor-pointer text-slate-800 underline underline-offset-2 hover:text-slate-900">
                      {destination(s)}
                    </Link>
                  </dd>
                  <dt className="text-slate-500">时间</dt>
                  <dd className="text-slate-800">
                    <span className="font-mono text-xs">{s.cron}</span>
                    <span className="text-slate-500"> · {s.timezone}</span>
                  </dd>
                  <dt className="text-slate-500">运行</dt>
                  <dd className="text-slate-800">
                    下次 {formatTime(s.next_run_at)} · 上次 {formatTime(s.last_run_at)}
                  </dd>
                </dl>
              </div>
              {s.can_manage && (
                <div className="-ml-2 flex flex-wrap items-center gap-1 sm:ml-0 sm:shrink-0">
                  <label className="flex cursor-pointer items-center gap-1.5 px-2 text-sm text-slate-700">
                    <input
                      type="checkbox"
                      className="h-4 w-4 cursor-pointer accent-indigo-600"
                      checked={s.enabled}
                      onChange={() => act(() => authed(`/api/schedules/${s.id}`, {method: 'PATCH', body: {enabled: !s.enabled}}))}
                      aria-label={`启用 ${label(s)}`}
                    />
                    启用
                  </label>
                  <Button size="sm" variant="ghost" onClick={() => act(() => authed(`/api/schedules/${s.id}/run`, {method: 'POST'}))} aria-label={`立即运行 ${label(s)}`}>
                    <Icon name="play" size={14} />
                    <span className="hidden sm:inline">立即运行</span>
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => setEditing(s)} aria-label={`编辑 ${label(s)}`}>
                    编辑
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => remove(s)} aria-label={`删除 ${label(s)}`}>
                    删除
                  </Button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      {editing && (
        <ScheduleForm
          schedule={editing}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            schedules.reload();
          }}
        />
      )}
    </Card>
  );
}

/** Edits the timing and instruction of an existing task. */
function ScheduleForm({schedule, onClose, onSaved}: {schedule: Schedule; onClose(): void; onSaved(): void}) {
  const {authed} = useAuth();
  const [form, setForm] = useState({
    description: schedule.description,
    cron: schedule.cron,
    timezone: schedule.timezone,
    instruction: schedule.instruction,
    enabled: schedule.enabled,
  });
  const [error, setError] = useState<string | null>(null);
  const set = (k: 'description' | 'cron' | 'timezone' | 'instruction') => (e: {target: {value: string}}) =>
    setForm({...form, [k]: e.target.value});

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await authed(`/api/schedules/${schedule.id}`, {method: 'PATCH', body: form});
      onSaved();
    } catch (err) {
      setError((err as Error).message);
    }
  };

  return (
    <Modal open wide title="编辑定时任务" onClose={onClose}>
      <form onSubmit={submit}>
        <Notice tone="error">{error}</Notice>
        <TextInput label="描述" value={form.description} onChange={set('description')} />
        <div className="grid gap-x-4 sm:grid-cols-2">
          <TextInput label="Cron" value={form.cron} onChange={set('cron')} required placeholder="0 9 * * 1-5" hint="分 时 日 月 周" />
          <TextInput label="时区" value={form.timezone} onChange={set('timezone')} required />
        </div>
        <TextArea label="指令" rows={4} value={form.instruction} onChange={set('instruction')} required hint="每次触发时发给 Bot 的完整指令。" />
        <Toggle label="启用" checked={form.enabled} onChange={(v) => setForm({...form, enabled: v})} />
        <div className="flex justify-end gap-2">
          <Button onClick={onClose}>取消</Button>
          <Button type="submit" variant="primary">
            保存
          </Button>
        </div>
      </form>
    </Modal>
  );
}
