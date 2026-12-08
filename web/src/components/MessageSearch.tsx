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

/** Matches the backend default page size for `/messages/search`. */
const SEARCH_PAGE_SIZE = 50;

/** Normalizes IME composition separators (e.g. macOS Pinyin U+2006) and splits query tokens. */
function searchTokens(raw: string): string[] {
  return raw
    .replace(/[\u2006\u200b]+/g, ' ')
    .trim()
    .split(/\s+/)
    .filter(Boolean);
}

/** Splits `text` into plain / highlighted runs matching any token (case-insensitive). */
function highlightRuns(text: string, tokens: string[]): Array<{text: string; hit: boolean}> {
  if (!text || tokens.length === 0) return [{text, hit: false}];
  const escaped = [...tokens]
    .sort((a, b) => b.length - a.length)
    .map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
  const re = new RegExp(`(${escaped.join('|')})`, 'gi');
  const runs: Array<{text: string; hit: boolean}> = [];
  let last = 0;
  for (const m of text.matchAll(re)) {
    const idx = m.index ?? -1;
    if (idx < 0) continue;
    if (idx > last) runs.push({text: text.slice(last, idx), hit: false});
    runs.push({text: m[0], hit: true});
    last = idx + m[0].length;
  }
  if (last < text.length) runs.push({text: text.slice(last), hit: false});
  return runs.length ? runs : [{text, hit: false}];
}

/** Cuts `content` around the first matching phrase or token and highlights matches. */
function snippetRuns(content: string, query: string): Array<{text: string; hit: boolean}> {
  const tokens = searchTokens(query);
  if (!content) return [];
  const lower = content.toLowerCase();
  const phrase = query.trim().toLowerCase();
  let at = phrase ? lower.indexOf(phrase) : -1;
  let matchLen = phrase.length;
  if (at < 0) {
    let best = -1;
    let bestLen = 0;
    for (const tok of tokens) {
      const idx = lower.indexOf(tok.toLowerCase());
      if (idx >= 0 && (best < 0 || idx < best)) {
        best = idx;
        bestLen = tok.length;
      }
    }
    at = best;
    matchLen = bestLen;
  }
  if (at < 0) {
    const preview = content.slice(0, PAD * 2) + (content.length > PAD * 2 ? '…' : '');
    return [{text: preview, hit: false}];
  }
  const start = Math.max(0, at - PAD);
  const end = Math.min(content.length, at + Math.max(matchLen, 1) + PAD);
  const windowText = (start > 0 ? '…' : '') + content.slice(start, end) + (end < content.length ? '…' : '');
  return highlightRuns(windowText, tokens);
}

/** Returns attachment filenames on `msg` that match at least one search token. */
function matchedAttachmentNames(msg: ChatMessage, tokens: string[]): string[] {
  const list = msg.meta.attachments;
  if (!list?.length || tokens.length === 0) return [];
  const lowered = tokens.map((t) => t.toLowerCase());
  return list
    .map((a) => a.filename)
    .filter((name) => lowered.some((t) => name.toLowerCase().includes(t)));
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
  const [committedQuery, setCommittedQuery] = useState('');
  const [results, setResults] = useState<ChatMessage[] | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [searching, setSearching] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [miss, setMiss] = useState(false);
  const [jumpingId, setJumpingId] = useState<number | null>(null);
  const composingRef = useRef(false);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => input.current?.focus(), []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  // Debounced search; empty input clears the results. Waits for IME composition to settle.
  useEffect(() => {
    const q = committedQuery.replace(/[\u2006\u200b]+/g, ' ').trim();
    setMiss(false);
    if (!q) {
      setResults(null);
      setHasMore(false);
      setSearching(false);
      setError(null);
      return;
    }
    let alive = true;
    setSearching(true);
    const timer = setTimeout(async () => {
      try {
        const found = await authed<ChatMessage[]>(
          `/api/chats/${chatId}/messages/search?q=${encodeURIComponent(q)}`,
        );
        if (alive) {
          setResults(found);
          setHasMore(found.length >= SEARCH_PAGE_SIZE);
          setSearching(false);
          setError(null);
        }
      } catch (e) {
        if (alive) {
          setSearching(false);
          setError((e as Error).message);
        }
      }
    }, 300);
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [committedQuery, chatId, authed]);

  const loadMore = async () => {
    const q = committedQuery.replace(/[\u2006\u200b]+/g, ' ').trim();
    if (!q || !results?.length || loadingMore || !hasMore) return;
    const oldestId = results[results.length - 1].id;
    setLoadingMore(true);
    try {
      const more = await authed<ChatMessage[]>(
        `/api/chats/${chatId}/messages/search?q=${encodeURIComponent(q)}&before=${oldestId}`,
      );
      setResults((cur) => {
        if (!cur) return more;
        const seen = new Set(cur.map((m) => m.id));
        return [...cur, ...more.filter((m) => !seen.has(m.id))];
      });
      setHasMore(more.length >= SEARCH_PAGE_SIZE);
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoadingMore(false);
    }
  };

  const open = async (msg: ChatMessage) => {
    if (jumpingId !== null) return;
    setMiss(false);
    setJumpingId(msg.id);
    onHighlight?.(committedQuery.replace(/[\u2006\u200b]+/g, ' ').trim());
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

  const cleanQuery = committedQuery.replace(/[\u2006\u200b]+/g, ' ').trim();
  const tokens = searchTokens(cleanQuery);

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
              onCompositionStart={() => {
                composingRef.current = true;
              }}
              onCompositionEnd={(e) => {
                composingRef.current = false;
                setCommittedQuery(e.currentTarget.value);
              }}
              onChange={(e) => {
                const next = e.target.value;
                setQuery(next);
                if (!composingRef.current) setCommittedQuery(next);
              }}
              placeholder="输入关键词（支持空格多词与附件名）"
              aria-label="搜索关键词"
              className="w-full rounded-lg border border-slate-200 py-2 pr-8 pl-9 text-sm outline-none focus:border-indigo-400"
            />
            {searching && (
              <span aria-hidden className="pointer-events-none absolute top-3 right-2.5 text-slate-400">
                <Spinner className="size-3.5" />
              </span>
            )}
          </div>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-3 pt-2 pb-4">
          <Notice tone="error">{error}</Notice>
          {miss && <Notice tone="error">那条消息加载不出来了，可能已被删除或撤回。</Notice>}
          {results === null ? (
            cleanQuery ? (
              <Loading />
            ) : (
              <p className="py-10 text-center text-sm text-slate-500">
                按内容关键词或附件名搜索本会话的全部历史消息
              </p>
            )
          ) : results.length === 0 ? (
            <p className="py-10 text-center text-sm text-slate-500">没有匹配「{cleanQuery}」的消息</p>
          ) : (
            <>
              <p className="px-1 pb-1.5 text-xs text-slate-500">
                {hasMore ? `已显示最近 ${results.length} 条匹配，可加载更早记录` : `共找到 ${results.length} 条匹配消息`}
              </p>
              <ul className="space-y-1" aria-label="搜索结果">
                {results.map((msg) => {
                  const runs = snippetRuns(msg.content ?? '', cleanQuery);
                  const matchedFiles = matchedAttachmentNames(msg, tokens);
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
                        {runs.length > 0 && (
                          <span className="mt-0.5 block text-sm break-words text-slate-800">
                            {runs.map((part, idx) =>
                              part.hit ? (
                                <mark key={idx} className="rounded-sm bg-amber-200/90 px-0.5 text-slate-900">
                                  {part.text}
                                </mark>
                              ) : (
                                <span key={idx}>{part.text}</span>
                              ),
                            )}
                          </span>
                        )}
                        {matchedFiles.length > 0 && (
                          <span className="mt-1 flex flex-wrap gap-1">
                            {matchedFiles.map((fname, fi) => (
                              <span
                                key={fi}
                                className="inline-flex max-w-full items-center gap-1 rounded bg-white px-1.5 py-0.5 text-xs text-slate-600 ring-1 ring-slate-200/80"
                              >
                                <span aria-hidden>📎</span>
                                <span className="truncate">
                                  {highlightRuns(fname, tokens).map((part, pi) =>
                                    part.hit ? (
                                      <mark key={pi} className="rounded-sm bg-amber-200/90 px-0.5 text-slate-900">
                                        {part.text}
                                      </mark>
                                    ) : (
                                      <span key={pi}>{part.text}</span>
                                    ),
                                  )}
                                </span>
                              </span>
                            ))}
                          </span>
                        )}
                      </button>
                    </li>
                  );
                })}
              </ul>
              {hasMore && (
                <div className="mt-3 text-center">
                  <button
                    type="button"
                    disabled={loadingMore}
                    onClick={() => void loadMore()}
                    className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-50 disabled:cursor-wait disabled:opacity-60"
                  >
                    {loadingMore && <Spinner className="size-3" />}
                    {loadingMore ? '加载中…' : '加载更早的匹配消息'}
                  </button>
                </div>
              )}
            </>
          )}
        </div>
      </aside>
    </>
  );
}
