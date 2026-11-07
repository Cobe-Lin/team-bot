/**
 * @fileoverview Scheduled tasks: describe a recurring job in plain language,
 * let the tool model propose a cron, confirm or edit it, and manage runs.
 */
import {useState} from 'react';
import type {FormEvent} from 'react';

import {useAuth} from '../auth';
import {Icon} from '../components/icons';
import {Badge, Button, Card, EmptyState, Loading, Modal, Notice, PageHeader, Select, TextArea, TextInput, Toggle} from '../components/ui';
import {useApi} from '../hooks';
import type {Bot, Chat, Schedule, ScheduleProposal} from '../types';

function formatTime(iso: string | null): string {
  if (!iso) return '—';
  return new Date(iso).toLocaleString('zh-CN', {month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit'});
}

/** The browser's IANA time zone, falling back to UTC. */
export function localZone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
  } catch {
    return 'UTC';
  }
}

/** Lists the user's scheduled tasks with toggles and run-now. */
export function SchedulesPage() {
  const {authed} = useAuth();
  const schedules = useApi<Schedule[]>('/api/schedules');
  const [editing, setEditing] = useState<Schedule | 'new' | null>(null);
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

  const toggle = (s: Schedule) =>
    act(() => authed(`/api/schedules/${s.id}`, {method: 'PATCH', body: {enabled: !s.enabled}}));
  const runNow = (s: Schedule) => act(() => authed(`/api/schedules/${s.id}/run`, {method: 'POST'}));
  const remove = (s: Schedule) => {
    if (!confirm(`删除定时任务「${s.description || s.instruction}」？`)) return;
    void act(() => authed(`/api/schedules/${s.id}`, {method: 'DELETE'}));
  };

  return (
    <section>
      <PageHeader
        title="定时任务"
        subtitle="按计划给 Bot 发指令。全局任务的结果发到你和 Bot 的私聊，项目任务发到群聊。"
        actions={
          <Button variant="primary" onClick={() => setEditing('new')}>
            <Icon name="plus" size={16} />
            新建任务
          </Button>
        }
      />
      <Notice tone="error">{error ?? schedules.error}</Notice>
      {schedules.data === undefined ? (
        <Loading />
      ) : schedules.data.length === 0 ? (
        <EmptyState title="还没有定时任务">用一句话描述，比如「工作日早上 9 点汇总昨天的提交」。</EmptyState>
      ) : (
        <ul className="space-y-3">
          {schedules.data.map((s) => (
            <li key={s.id}>
              <Card className="p-4">
                <div className="flex flex-wrap items-start gap-3">
                  <Icon name="clock" className={`mt-0.5 shrink-0 ${s.enabled ? 'text-indigo-600' : 'text-slate-400'}`} />
                  <div className="min-w-0 flex-1">
                    <p className="flex flex-wrap items-center gap-2">
                      <span className="font-semibold text-slate-900">{s.description || s.instruction}</span>
                      {!s.enabled && <Badge>已暂停</Badge>}
                      {s.last_status && s.last_status !== 'ok' && <Badge tone="red">{s.last_status}</Badge>}
                    </p>
                    <p className="mt-1 text-sm text-slate-600">
                      {s.bot_name} · {s.chat_kind === 'group' ? `群聊「${s.chat_title}」` : '私聊'}
                    </p>
                    <p className="mt-1 font-mono text-xs text-slate-600">
                      {s.cron} · {s.timezone}
                    </p>
                    <p className="mt-1 text-xs text-slate-600">
                      下次 {formatTime(s.next_run_at)} · 上次 {formatTime(s.last_run_at)}
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center gap-1">
                    <label className="flex cursor-pointer items-center gap-1.5 px-2 text-sm text-slate-700">
                      <input
                        type="checkbox"
                        className="h-4 w-4 cursor-pointer accent-indigo-600"
                        checked={s.enabled}
                        onChange={() => toggle(s)}
                        aria-label={`启用 ${s.description || s.instruction}`}
                      />
                      启用
                    </label>
                    <Button size="sm" variant="ghost" onClick={() => runNow(s)} aria-label={`立即运行 ${s.description || s.instruction}`}>
                      <Icon name="play" size={14} />
                      <span className="hidden sm:inline">立即运行</span>
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => setEditing(s)}>
                      编辑
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => remove(s)} aria-label={`删除 ${s.description || s.instruction}`}>
                      删除
                    </Button>
                  </div>
                </div>
              </Card>
            </li>
          ))}
        </ul>
      )}
      {editing && (
        <ScheduleForm
          schedule={editing === 'new' ? null : editing}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            schedules.reload();
          }}
        />
      )}
    </section>
  );
}

function ScheduleForm({schedule, onClose, onSaved}: {schedule: Schedule | null; onClose(): void; onSaved(): void}) {
  const {authed} = useAuth();
  const bots = useApi<Bot[]>(schedule ? null : '/api/bots?scope=usable');
  const chats = useApi<Chat[]>(schedule ? null : '/api/chats');
  const [botId, setBotId] = useState('');
  const [chatId, setChatId] = useState('');
  const [description, setDescription] = useState(schedule?.description ?? '');
  const [cron, setCron] = useState(schedule?.cron ?? '');
  const [timezone, setTimezone] = useState(schedule?.timezone ?? localZone());
  const [instruction, setInstruction] = useState(schedule?.instruction ?? '');
  const [enabled, setEnabled] = useState(schedule?.enabled ?? true);
  const [nextRun, setNextRun] = useState<string | null>(schedule?.next_run_at ?? null);
  const [parsing, setParsing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const groups = (chats.data ?? []).filter((c) => c.kind === 'group');

  const parse = async () => {
    setParsing(true);
    setError(null);
    try {
      const p = await authed<ScheduleProposal>('/api/schedules/parse', {body: {text: description, timezone}});
      setCron(p.cron);
      setTimezone(p.timezone);
      setInstruction(p.instruction);
      setNextRun(p.next_run_at);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setParsing(false);
    }
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    const fields = {description, cron, timezone, instruction, enabled};
    try {
      if (schedule) {
        await authed(`/api/schedules/${schedule.id}`, {method: 'PATCH', body: fields});
      } else {
        await authed('/api/schedules', {body: {...fields, bot_id: Number(botId), chat_id: chatId ? Number(chatId) : null}});
      }
      onSaved();
    } catch (err) {
      setError((err as Error).message);
    }
  };

  return (
    <Modal open wide title={schedule ? '编辑定时任务' : '新建定时任务'} onClose={onClose}>
      <form onSubmit={submit}>
        <Notice tone="error">{error}</Notice>
        {!schedule && (
          <div className="grid gap-x-4 sm:grid-cols-2">
            <Select
              label="Bot"
              value={botId}
              onChange={(e) => setBotId(e.target.value)}
              required
              options={[{value: '', label: '选择 Bot', disabled: true}, ...(bots.data ?? []).map((b) => ({value: String(b.id), label: b.name}))]}
            />
            <Select
              label="结果发到"
              value={chatId}
              onChange={(e) => setChatId(e.target.value)}
              hint="群聊需要已经包含这个 Bot。"
              options={[{value: '', label: '我和 Bot 的私聊'}, ...groups.map((c) => ({value: String(c.id), label: `群聊：${c.title}`}))]}
            />
          </div>
        )}
        <TextInput
          label="描述"
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          placeholder="例如：工作日早上 9 点汇总昨天的提交并发给我"
        />
        <div className="-mt-2 mb-4 flex justify-end">
          <Button size="sm" onClick={parse} disabled={!description.trim() || parsing}>
            <Icon name="sparkles" size={14} />
            {parsing ? '解析中…' : '解析'}
          </Button>
        </div>
        <div className="grid gap-x-4 sm:grid-cols-2">
          <TextInput
            label="Cron"
            value={cron}
            onChange={(e) => setCron(e.target.value)}
            required
            placeholder="0 9 * * 1-5"
            hint={nextRun ? `下次运行 ${formatTime(nextRun)}` : '分 时 日 月 周'}
          />
          <TextInput label="时区" value={timezone} onChange={(e) => setTimezone(e.target.value)} required />
        </div>
        <TextArea label="指令" rows={4} value={instruction} onChange={(e) => setInstruction(e.target.value)} required hint="每次触发时以系统消息发给 Bot。" />
        <Toggle label="启用" checked={enabled} onChange={setEnabled} />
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
