/**
 * @fileoverview How full a bot's context is, and the "new topic" action
 * that makes bots forget the conversation so far.
 */
import {useState} from 'react';

import {useAuth} from '../auth';
import type {ChatMessage, Usage} from '../types';
import {Icon} from './icons';
import {Button, Modal, Notice} from './ui';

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

/** Usage of the newest bot reply in the current topic. */
export function latestUsage(messages: ChatMessage[] | null | undefined): Usage | null {
  for (const m of [...(messages ?? [])].reverse()) {
    if (m.kind === 'system' && m.meta.reset) return null;
    if (m.bot_id !== null && m.kind === 'text' && m.meta.usage) return m.meta.usage;
  }
  return null;
}

/** Context meter plus "新话题" button for a chat header. */
export function ContextControl({chatId, messages, busy, group = false}: {chatId: number; messages?: ChatMessage[] | null; busy: boolean; group?: boolean}) {
  const {authed} = useAuth();
  const [open, setOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const usage = latestUsage(messages);
  const share = contextShare(usage ?? undefined);
  const warn = share !== null && share >= WARN_AT;

  async function reset() {
    setPending(true);
    setError(null);
    try {
      await authed(`/api/chats/${chatId}/reset`, {body: {}});
      setOpen(false);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setPending(false);
    }
  }

  return (
    <>
      {share !== null && usage && (
        <span
          title={`上下文已用 ${formatTokens(usage.context_tokens!)} / ${formatTokens(usage.context_window!)} tokens`}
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
        aria-label="新话题"
        title="新话题：让 bot 忘掉之前的对话"
        className={warn ? 'text-amber-800' : ''}
      >
        <Icon name="newTopic" size={16} />
        <span className="hidden lg:inline">新话题</span>
      </Button>
      <Modal open={open} title="开启新话题" onClose={() => setOpen(false)}>
        <p className="text-sm text-slate-600">
          {group ? '群里的 bot ' : 'bot '}
          将不再记得之前的对话，下一条消息从头开始；聊天记录仍会保留。
          {warn && ' 当前上下文快满了，新话题能让回复更快、更准。'}
        </p>
        {busy && <p className="mt-2 text-sm text-amber-800">bot 正在回复，先停止或等它说完再开启。</p>}
        <Notice tone="error">{error}</Notice>
        <div className="mt-4 flex justify-end gap-2">
          <Button onClick={() => setOpen(false)}>取消</Button>
          <Button variant="primary" disabled={busy || pending} onClick={() => void reset()}>
            开启新话题
          </Button>
        </div>
      </Modal>
    </>
  );
}
