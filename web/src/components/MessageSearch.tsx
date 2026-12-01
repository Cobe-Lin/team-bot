/**
 * @fileoverview Keyword search over one chat's history, in a Feishu-style
 * panel that slides in from the right over the conversation. Results show a
 * highlighted snippet; clicking one pages the message list in, locks onto the
 * matched content and flashes the target message.
 */
import {useEffect, useRef, useState} from 'react';

import {useAuth} from '../auth';
import type {ChatMessage} from '../types';
import {Icon} from './icons';
import {Spinner} from './RunTrace';
import {Loading, Notice} from './ui';

/** Characters shown around the first match in a result snippet. */
const PAD = 40;

/** `content` cut to a snippet around `needle`, as plain + highlighted parts. */
function snippet(content: string, needle: string): {before: string; hit: string; after: string} {
  const at = content.toLowerCase().indexOf(needle.toLowerCase());
  if (at < 0) return {before: content.slice(0, PAD * 2), hit: '', after: ''};
  const start = Math.max(0, at - PAD);
  const end = Math.min(content.length, at + needle.length + PAD);
  return {
    before: (start > 0 ? '…' : '') + content.slice(start, at),
    hit: content.slice(at, at + needle.length),
    after: content.slice(at + needle.length, end) + (end < content.length ? '…' : ''),
  };
}

/** Searches `chatId`'s history; `jump` scrolls the list to a chosen message. */
export function MessageSearch({
  chatId,
  chatTitle,
  jump,
  onHighlight,
  onClose,
}: {
  chatId: number;
  chatTitle: string;
  jump(id: number): Promise<boolean>;
  /** Optional hook receiving the matched keyword right before jumping so the list can aim at it. */
  onHighlight?(query: string): void;
  onClose(): void;
}) {
  const {authed} = useAuth();
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<ChatMessage[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [miss, setMiss] = useState(false);
  const [jumpingId, setJumpingId] = useState<number | null>(null);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => input.current?.focus(), []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  // Debounced search; empty input clears the results.
  useEffect(() => {
    const q = query.trim();
    setMiss(false);
    if (!q) {
      setResults(null);
      setError(null);
      return;
    }
    let alive = true;
    const timer = setTimeout(async () => {
      try {
        const found = await authed<ChatMessage[]>(
          `/api/chats/${chatId}/messages/search?q=${encodeURIComponent(q)}`,
        );
        if (alive) {
          setResults(found);
          setError(null);
        }
      } catch (e) {
        if (alive) setError((e as Error).message);
      }
    }, 300);
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [query, chatId, authed]);

  const open = async (msg: ChatMessage) => {
    if (jumpingId !== null) return;
    setMiss(false);
    setJumpingId(msg.id);
    onHighlight?.(query.trim());
    try {
      if (!(await jump(msg.id))) {
        setMiss(true);
        return;
      }
      onClose();
    } finally {
      setJumpingId(null);
    }
  };

  const time = (msg: ChatMessage) =>
    new Date(msg.created_at).toLocaleString('zh-CN', {
      year: 'numeric',
      month: 'numeric',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    });

  return (
    <>
      <style>{`@keyframes msg-search-in{from{transform:translateX(100%)}to{transform:translateX(0)}}`}</style>
      <aside
        role="dialog"
        aria-label="搜索聊天记录"
        className="fixed inset-y-0 right-0 z-40 flex w-[26rem] max-w-[92vw] flex-col border-l border-slate-200 bg-white shadow-2xl"
        style={{animation: 'msg-search-in .18s ease-out'}}
      >
        <div className="flex items-center justify-between border-b border-slate-100 px-4 py-3">
          <p className="truncate font-medium text-slate-900">
            聊天记录
            <span className="ml-1 text-sm font-normal text-slate-500">{chatTitle}</span>
          </p>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭搜索"
            title="关闭（Esc）"
            className="cursor-pointer rounded-md p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-900"
          >
            <Icon name="close" size={18} />
          </button>
        </div>
        <div className="px-4 pt-3">
          <div className="relative">
            <Icon name="search" size={16} className="absolute top-3 left-3 text-slate-400" />
            <input
              ref={input}
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="输入关键词，查找历史消息"
              aria-label="搜索关键词"
              className="w-full rounded-lg border border-slate-200 py-2 pr-3 pl-9 text-sm outline-none focus:border-indigo-400"
            />
          </div>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-3 pt-2 pb-4">
          <Notice tone="error">{error}</Notice>
          {miss && <Notice tone="error">那条消息加载不出来了，可能已被删除或撤回。</Notice>}
          {results === null ? (
            query.trim() ? (
              <Loading />
            ) : (
              <p className="py-10 text-center text-sm text-slate-500">
                按内容关键词搜索本会话的全部历史消息
              </p>
            )
          ) : results.length === 0 ? (
            <p className="py-10 text-center text-sm text-slate-500">没有匹配「{query.trim()}」的消息</p>
          ) : (
            <ul className="space-y-1" aria-label="搜索结果">
              {results.map((msg) => {
                const parts = snippet(msg.content ?? '', query.trim());
                const loading = jumpingId === msg.id;
                return (
                  <li key={msg.id}>
                    <button
                      type="button"
                      disabled={jumpingId !== null}
                      onClick={() => void open(msg)}
                      className="w-full cursor-pointer rounded-lg border-0 bg-slate-50 px-3 py-2 text-left transition-colors hover:bg-indigo-50 disabled:cursor-wait disabled:opacity-70"
                    >
                      <span className="flex items-baseline justify-between gap-2 text-xs text-slate-500">
                        <span className="flex min-w-0 items-center gap-1.5 font-medium text-slate-700">
                          <span className="truncate">{msg.sender_name || '—'}</span>
                          {loading && <Spinner className="size-3 shrink-0" />}
                        </span>
                        <time className="shrink-0 tabular-nums">{time(msg)}</time>
                      </span>
                      <span className="mt-0.5 block text-sm break-words text-slate-800">
                        {parts.before}
                        {parts.hit && (
                          <mark className="rounded-sm bg-amber-200/90 px-0.5 text-slate-900">{parts.hit}</mark>
                        )}
                        {parts.after}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </aside>
    </>
  );
}
