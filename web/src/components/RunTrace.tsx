/**
 * @fileoverview A bot reply's working process: live status while it runs,
 * then a collapsed "thought / used N tools / took Xs" summary that expands
 * into the reasoning and each tool call with its input and output.
 */
import {useEffect, useState} from 'react';

import {useAuth} from '../auth';
import type {ChatMessage, ToolCall} from '../types';
import {contextShare, formatTokens} from './ContextControl';
import {Icon} from './icons';

/** Re-renders every second while `active`; returns the current time in ms. */
export function useNow(active: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [active]);
  return now;
}

/** Formats a duration in ms as "8 秒" or "2 分 05 秒". */
export function formatDuration(ms: number): string {
  const total = Math.max(0, Math.round(ms / 1000));
  if (total < 60) return `${total} 秒`;
  const m = Math.floor(total / 60);
  const s = total % 60;
  if (m < 60) return `${m} 分 ${String(s).padStart(2, '0')} 秒`;
  return `${Math.floor(m / 60)} 小时 ${m % 60} 分`;
}

function since(start: string | undefined, end: number): number | null {
  const t = start ? Date.parse(start) : NaN;
  return Number.isNaN(t) ? null : end - t;
}

/** Small spinning ring used for "in progress". */
export function Spinner({className = ''}: {className?: string}) {
  return (
    <span
      aria-hidden
      className={`inline-block size-3.5 shrink-0 animate-spin rounded-full border-2 border-indigo-200 border-t-indigo-600 ${className}`}
    />
  );
}

function ToolRow({tool, now}: {tool: ToolCall; now: number}) {
  const [open, setOpen] = useState(false);
  const running = tool.ok === null;
  const end = tool.finished_at ? Date.parse(tool.finished_at) : now;
  const took = since(tool.started_at, end);
  const hasDetail = Boolean(tool.input || tool.output || tool.has_output);
  return (
    <li className="min-w-0">
      <button
        type="button"
        onClick={() => hasDetail && setOpen(!open)}
        aria-expanded={hasDetail ? open : undefined}
        className={`flex w-full min-w-0 items-center gap-2 rounded-md px-1.5 py-1 text-left text-xs ${
          hasDetail ? 'cursor-pointer hover:bg-slate-100' : 'cursor-default'
        }`}
      >
        {running ? (
          <Spinner />
        ) : (
          <Icon
            name={tool.ok ? 'check' : 'close'}
            size={14}
            className={`shrink-0 ${tool.ok ? 'text-emerald-600' : 'text-red-600'}`}
            aria-label={tool.ok ? '成功' : '失败'}
          />
        )}
        <span className="shrink-0 font-mono font-semibold text-slate-700">{tool.name}</span>
        <span className="min-w-0 flex-1 truncate font-mono text-slate-500" title={tool.summary}>
          {tool.summary}
        </span>
        {took !== null && (running || took >= 1000) && (
          <span className="shrink-0 tabular-nums text-slate-500">{formatDuration(took)}</span>
        )}
        {hasDetail && (
          <Icon name="chevron" size={14} className={`shrink-0 text-slate-400 transition-transform ${open ? 'rotate-90' : ''}`} />
        )}
      </button>
      {open && (
        <div className="mt-1 mb-2 ml-6 space-y-1.5">
          {tool.input && <Detail label="输入" text={tool.input} />}
          {tool.output && <Detail label="输出" text={tool.output} />}
          {!tool.output && tool.has_output && <p className="text-[11px] text-slate-500">正在加载输出…</p>}
        </div>
      )}
    </li>
  );
}

function Detail({label, text}: {label: string; text: string}) {
  return (
    <div>
      <p className="mb-0.5 text-[11px] font-medium text-slate-500">{label}</p>
      <pre className="max-h-64 overflow-auto rounded-md border border-slate-200 bg-white p-2 font-mono text-[11px] leading-relaxed whitespace-pre-wrap break-words text-slate-700">
        {text}
      </pre>
    </div>
  );
}

function UsageLine({usage}: {usage: NonNullable<ChatMessage['meta']['usage']>}) {
  const bits: string[] = [];
  if (usage.context_tokens) {
    bits.push(
      usage.context_window
        ? `上下文 ${formatTokens(usage.context_tokens)} / ${formatTokens(usage.context_window)}`
        : `上下文 ${formatTokens(usage.context_tokens)}`,
    );
  }
  if (usage.input_tokens) bits.push(`输入 ${formatTokens(usage.input_tokens)}`);
  if (usage.output_tokens) bits.push(`输出 ${formatTokens(usage.output_tokens)}`);
  if (usage.cost_usd) bits.push(`$${usage.cost_usd.toFixed(usage.cost_usd < 0.01 ? 4 : 2)}`);
  if (!bits.length) return null;
  return <p className="font-mono text-[11px] text-slate-500">{bits.join(' · ')}</p>;
}

/** What a running reply is doing right now, for the status line. */
function currentStep(msg: ChatMessage): string {
  const tools = msg.meta.tools ?? [];
  const active = [...tools].reverse().find((t) => t.ok === null);
  if (active) return `正在运行 ${active.name}`;
  if (msg.content) return '正在回复';
  if (msg.meta.thinking) return '正在思考';
  return tools.length ? '正在处理' : '准备中';
}

/**
 * Process header above a bot reply. Renders nothing for a finished reply
 * that neither thought nor used tools.
 */
export function RunTrace({msg}: {msg: ChatMessage}) {
  const running = msg.status === 'streaming';
  const now = useNow(running);
  const {authed} = useAuth();
  const [open, setOpen] = useState(false);
  // History pages leave out tool outputs and long reasoning; the full
  // message is fetched the first time its process is opened.
  const [full, setFull] = useState<ChatMessage['meta'] | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  // Fold the process away once the answer is in, like the big chat apps.
  useEffect(() => {
    if (!running) setOpen(false);
  }, [running]);
  const trimmed = Boolean(msg.meta.trimmed) && !full;
  useEffect(() => {
    if (!open || !trimmed) return;
    let live = true;
    setLoadFailed(false);
    authed<ChatMessage>(`/api/chats/${msg.chat_id}/messages/${msg.id}`)
      .then((m) => live && setFull(m.meta))
      .catch(() => live && setLoadFailed(true));
    return () => {
      live = false;
    };
  }, [open, trimmed, authed, msg.chat_id, msg.id]);
  const meta = full ?? msg.meta;
  const tools = meta.tools ?? [];
  const thinking = meta.thinking ?? '';
  const start = msg.meta.started_at ?? msg.created_at;
  const end = !running && msg.meta.finished_at ? Date.parse(msg.meta.finished_at) : now;
  const took = since(start, end);
  const usage = msg.meta.usage;
  const share = contextShare(usage);
  const notes: string[] = [];
  if (msg.meta.handoff) notes.push(`已切换引擎，带入此前 ${msg.meta.handoff} 条消息`);
  if (msg.meta.persona_updated) notes.push('已应用新的 bot 设定');
  const hasBody = tools.length > 0 || thinking.length > 0 || Boolean(usage) || notes.length > 0;
  if (!running && !hasBody) return null;

  const parts: string[] = [];
  if (running) parts.push(currentStep(msg));
  else {
    if (thinking) parts.push('已思考');
    if (tools.length) parts.push(`调用 ${tools.length} 个工具`);
    if (msg.status === 'interrupted') parts.push('已中断');
    if (msg.status === 'error') parts.push('出错');
    if (!thinking && !tools.length && notes.length) parts.push(notes[0]);
  }
  if (running && tools.length) parts.push(`${tools.length} 个工具`);
  if (took !== null && (running || took >= 1000)) parts.push(running ? formatDuration(took) : `用时 ${formatDuration(took)}`);
  if (share !== null) parts.push(`上下文 ${Math.round(share * 100)}%`);

  return (
    <div className="mb-1.5 min-w-0" data-testid="run-trace">
      <button
        type="button"
        onClick={() => hasBody && setOpen(!open)}
        aria-expanded={hasBody ? open : undefined}
        className={`inline-flex max-w-full items-center gap-1.5 rounded-full py-1 pr-2.5 pl-2 text-xs ${
          running ? 'bg-indigo-50 text-indigo-800' : 'text-slate-600 hover:bg-slate-100'
        } ${hasBody ? 'cursor-pointer' : 'cursor-default'}`}
      >
        {running ? <Spinner /> : <Icon name={thinking ? 'brain' : 'wrench'} size={14} className="shrink-0 text-slate-500" />}
        <span className="truncate" role={running ? 'status' : undefined}>
          {parts.join(' · ')}
        </span>
        {hasBody && <Icon name="chevron" size={14} className={`shrink-0 transition-transform ${open ? 'rotate-90' : ''}`} />}
      </button>
      {open && (
        <div className="mt-1 ml-3 space-y-2 border-l-2 border-slate-200 pl-3">
          {notes.map((n) => (
            <p key={n} className="text-xs text-slate-600">
              {n}
            </p>
          ))}
          {thinking && (
            <p className="max-h-72 overflow-y-auto text-xs leading-relaxed whitespace-pre-wrap break-words text-slate-600">
              {thinking}
              {trimmed && '…'}
            </p>
          )}
          {loadFailed && <p className="text-xs text-red-700">完整过程加载失败，请收起后重试</p>}
          {tools.length > 0 && (
            <ul className="space-y-0.5">
              {tools.map((t) => (
                <ToolRow key={t.id} tool={t} now={now} />
              ))}
            </ul>
          )}
          {usage && <UsageLine usage={usage} />}
        </div>
      )}
    </div>
  );
}
