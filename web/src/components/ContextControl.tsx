/**
 * @fileoverview How full a bot's context is, and the actions that free it:
 * compacting (the bot sums up and continues from the summary) and starting a
 * new topic (the bot forgets the conversation so far).
 */
import {useState} from 'react';

import {useAuth} from '../auth';
import type {ChatMessage, Usage} from '../types';
import {Icon} from './icons';
import {Button, Modal, Notice, Select} from './ui';

/** Share of the context window above which the meter turns amber. */
const WARN_AT = 0.8;

/** Context share in [0, 1], or `null` when the harness did not say. */
export function contextShare(usage: Usage | undefined): number | null {
  if (!usage?.context_tokens || !usage.context_window) return null;
  return Math.min(1, usage.context_tokens / usage.context_window);
}

/** Formats a token count as "8.2k" / "1.2M". */
export function formatTokens(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1).replace(/\.0$/, '')}M`;
  if (n >= 1000) return `${(n / 1000).toFixed(1).replace(/\.0$/, '')}k`;
  return String(n);
}

/**
 * Usage of the newest bot reply in the current topic.
 *
 * @param botId Only this bot's replies; a new-topic note for another bot is
 *     skipped. Without it, any new-topic note ends the search.
 */
export function latestUsage(messages: ChatMessage[] | null | undefined, botId?: number): Usage | null {
  for (const m of [...(messages ?? [])].reverse()) {
    if (m.kind === 'system' && m.meta.reset && (botId === undefined || m.meta.bot_id === undefined || m.meta.bot_id === botId)) return null;
    if (m.bot_id !== null && (botId === undefined || m.bot_id === botId) && m.kind === 'text' && m.meta.usage) return m.meta.usage;
  }
  return null;
}

/** A bot in the chat, for picking whose context to manage. */
export interface ContextBot {
  id: number;
  name: string;
}

/**
 * Context meter plus the context button for a chat header.
 *
 * The button opens a dialog to compact a bot's context (it sums up the
 * conversation and continues from the summary) or start a new topic (it
 * forgets everything). In a group, `bots` lets the user pick one bot or all.
 */
export function ContextControl({
  chatId,
  messages,
  busy,
  bots,
  busyBotIds = [],
}: {
  chatId: number;
  messages?: ChatMessage[] | null;
  busy: boolean;
  bots?: ContextBot[];
  busyBotIds?: number[];
}) {
  const {authed} = useAuth();
  const [open, setOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState<'compact' | 'reset' | null>(null);
  const [target, setTarget] = useState('');
  const group = bots !== undefined;
  const botId = target ? Number(target) : undefined;
  const picked = bots?.find((b) => b.id === botId);
  const usage = latestUsage(messages, group ? botId : undefined);
  const share = contextShare(usage ?? undefined);
  // The header meter follows the fullest bot, so a group warns when any bot is near the limit.
  const fullest = group
    ? Math.max(0, ...bots.map((b) => contextShare(latestUsage(messages, b.id) ?? undefined) ?? 0))
    : (share ?? 0);
  const warn = fullest >= WARN_AT;
  const headerUsage = group ? null : usage;
  const targetBusy = botId === undefined ? busy : busyBotIds.includes(botId);
  const who = picked ? picked.name : group ? '群里的 bot' : 'bot';

  async function run(action: 'compact' | 'reset') {
    setPending(action);
    setError(null);
    try {
      await authed(`/api/chats/${chatId}/${action}`, {body: botId === undefined ? {} : {bot_id: botId}});
      setOpen(false);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setPending(null);
    }
  }

  return (
    <>
      {share !== null && headerUsage && (
        <span
          title={`上下文已用 ${formatTokens(headerUsage.context_tokens!)} / ${formatTokens(headerUsage.context_window!)} tokens`}
          className={`hidden items-center gap-1.5 rounded-full px-2 py-1 text-xs tabular-nums xl:inline-flex ${
            warn ? 'bg-amber-50 text-amber-800' : 'text-slate-600'
          }`}
          data-testid="context-meter"
        >
          <span aria-hidden className="h-1.5 w-10 overflow-hidden rounded-full bg-slate-200">
            <span className={`block h-full rounded-full ${warn ? 'bg-amber-500' : 'bg-indigo-500'}`} style={{width: `${Math.max(4, share * 100)}%`}} />
          </span>
          上下文 {Math.round(share * 100)}%
        </span>
      )}
      <Button
        size="sm"
        variant="ghost"
        onClick={() => {
          setError(null);
          setOpen(true);
        }}
        aria-label="管理上下文"
        title="压缩上下文或开启新话题"
        className={warn ? 'text-amber-800' : ''}
      >
        <Icon name="newTopic" size={16} />
        <span className="hidden lg:inline">上下文</span>
      </Button>
      <Modal open={open} title="管理上下文" onClose={() => setOpen(false)}>
        {group && bots.length > 0 && (
          <Select
            label="对哪个 bot"
            hint="每个 bot 有自己的上下文"
            value={target}
            onChange={(e) => setTarget(e.target.value)}
            options={[{value: '', label: '全部 bot'}, ...bots.map((b) => ({value: String(b.id), label: b.name}))]}
          />
        )}
        {share !== null && usage && (group ? botId !== undefined : true) && (
          <p className={`mt-3 text-sm tabular-nums ${share >= WARN_AT ? 'text-amber-800' : 'text-slate-600'}`} data-testid="context-share">
            {picked ? `${picked.name} ` : ''}上下文已用 {Math.round(share * 100)}%（{formatTokens(usage.context_tokens!)} / {formatTokens(usage.context_window!)} tokens）
          </p>
        )}
        <div className="mt-3 space-y-3 text-sm text-slate-600">
          <p>
            <span className="font-medium text-slate-900">压缩上下文：</span>
            {who}先把到目前为止的对话写成一份摘要，之后从摘要继续，记得要点但占用更少上下文。
          </p>
          <p>
            <span className="font-medium text-slate-900">开启新话题：</span>
            {who}完全忘掉之前的对话，下一条消息从头开始。
          </p>
          <p className="text-slate-500">两种方式都会保留聊天记录。{warn && '当前上下文快满了，建议压缩。'}</p>
        </div>
        {targetBusy && <p className="mt-2 text-sm text-amber-800">bot 正在回复，先停止或等它说完再操作。</p>}
        <Notice tone="error">{error}</Notice>
        <div className="mt-4 flex flex-wrap justify-end gap-2">
          <Button onClick={() => setOpen(false)}>取消</Button>
          <Button disabled={targetBusy || pending !== null} onClick={() => void run('reset')}>
            {pending === 'reset' ? '开启中…' : '开启新话题'}
          </Button>
          <Button variant="primary" disabled={targetBusy || pending !== null} onClick={() => void run('compact')}>
            {pending === 'compact' ? '提交中…' : '压缩上下文'}
          </Button>
        </div>
      </Modal>
    </>
  );
}
