/**
 * @fileoverview Keyword and time-range search over one chat or across all chats
 * the user belongs to, in a Feishu-style drawer that slides in from the right.
 * Clicking a result in the current chat scrolls and flashes it; clicking one
 * from another chat switches to that chat and jumps straight to the message.
 */
import {useEffect, useMemo, useRef, useState} from 'react';

import {useAuth} from '../auth';
import type {ChatMessage} from '../types';
import {Icon} from './icons';
import {Spinner} from './RunTrace';
import {Loading, Notice} from './ui';

/** Characters shown around the first match in a result snippet. */
const PAD = 40;

/** Matches the backend default page size for `/messages/search`. */
const SEARCH_PAGE_SIZE = 50;

export type SearchScope = 'chat' | 'all';
type TimePreset = 'all' | 'today' | '7d' | '30d' | 'custom';

/** Normalizes IME composition separators (e.g. macOS Pinyin U+2006) and splits query tokens. */
function searchTokens(raw: string): string[] {
  return raw
    .replace(/[\u2006\u200b]+/g, ' ')
    .trim()
    .split(/\s+/)
    .filter(Boolean);
}

/** Formats a local Date as `YYYY-MM-DD` for `<input type="date">`. */
function localDateString(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

/** Converts a local `YYYY-MM-DD` date string into an inclusive UTC ISO bound. */
function localDateBoundIso(yyyyMmDd: string, endOfDay: boolean): string | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(yyyyMmDd.trim());
  if (!m) return null;
  const year = Number(m[1]);
  const month = Number(m[2]) - 1;
  const day = Number(m[3]);
  const dt = endOfDay
    ? new Date(year, month, day, 23, 59, 59, 999)
    : new Date(year, month, day, 0, 0, 0, 0);
  return Number.isNaN(dt.getTime()) ? null : dt.toISOString();
}

/** Computes `{since, until}` ISO strings for the active preset / custom date inputs. */
function computeTimeBounds(
  preset: TimePreset,
  fromDate: string,
  toDate: string,
): {since: string | null; until: string | null; invalid: boolean} {
  if (preset === 'all') return {since: null, until: null, invalid: false};
  if (preset === 'custom') {
    if (fromDate && toDate && fromDate > toDate) {
      return {since: null, until: null, invalid: true};
    }
    return {
      since: fromDate ? localDateBoundIso(fromDate, false) : null,
      until: toDate ? localDateBoundIso(toDate, true) : null,
      invalid: false,
    };
  }
  const now = new Date();
  const end = new Date(now.getFullYear(), now.getMonth(), now.getDate(), 23, 59, 59, 999);
  const daysBack = preset === 'today' ? 0 : preset === '7d' ? 6 : 29;
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate() - daysBack, 0, 0, 0, 0);
  return {since: start.toISOString(), until: end.toISOString(), invalid: false};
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

/** Builds the search API URL; omits unset params so single-chat keyword queries stay compact. */
function buildSearchUrl(
  scope: SearchScope,
  chatId: number | null,
  q: string,
  since: string | null,
  until: string | null,
  before?: number,
): string {
  const base =
    scope === 'chat' && chatId !== null
      ? `/api/chats/${chatId}/messages/search`
      : '/api/chats/messages/search';
  const parts: string[] = [];
  if (q) parts.push(`q=${encodeURIComponent(q)}`);
  if (since) parts.push(`since=${encodeURIComponent(since)}`);
  if (until) parts.push(`until=${encodeURIComponent(until)}`);
  if (before !== undefined) parts.push(`before=${before}`);
  return `${base}?${parts.join('&')}`;
}

/** Searches one chat or all chats by keyword and/or time range. */
export function MessageSearch({
  chatId,
  chatTitle,
  initialScope,
  initialQuery = '',
  jump,
  onOpenChatMessage,
  onHighlight,
  onClose,
}: {
  /** Active chat id, or null when opened globally from the chat list. */
  chatId: number | null;
  chatTitle?: string;
  /** Defaults to `'chat'` when inside a chat, otherwise `'all'`. */
  initialScope?: SearchScope;
  /** Optional initial keyword prefilled when launched from CommandPalette. */
  initialQuery?: string;
  jump?(id: number): Promise<boolean>;
  /** Called when a result belongs to another chat (or opened globally from chat list). */
  onOpenChatMessage?(chatId: number, messageId: number, keyword: string): void;
  /** Optional hook receiving the matched keyword right before jumping so the list can aim at it. */
  onHighlight?(query: string): void;
  onClose(): void;
}) {
  const {authed} = useAuth();
  const [scope, setScope] = useState<SearchScope>(() =>
    chatId === null ? 'all' : (initialScope ?? 'chat'),
  );
  const [preset, setPreset] = useState<TimePreset>('all');
  const [fromDate, setFromDate] = useState('');
  const [toDate, setToDate] = useState('');
  const [query, setQuery] = useState(initialQuery);
  const [committedQuery, setCommittedQuery] = useState(initialQuery);
  const [results, setResults] = useState<ChatMessage[] | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [searching, setSearching] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [miss, setMiss] = useState(false);
  const [jumpingId, setJumpingId] = useState<number | null>(null);
  const composingRef = useRef(false);
  const input = useRef<HTMLInputElement>(null);

  const effectiveScope: SearchScope = chatId === null ? 'all' : scope;
  const cleanQuery = committedQuery.replace(/[\u2006\u200b]+/g, ' ').trim();
  const bounds = useMemo(() => computeTimeBounds(preset, fromDate, toDate), [preset, fromDate, toDate]);
  const hasFilter = Boolean(cleanQuery || bounds.since || bounds.until);

  useEffect(() => input.current?.focus(), []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  // Debounced search; runs whenever keyword, scope or time range changes.
  useEffect(() => {
    setMiss(false);
    if (bounds.invalid) {
      setResults(null);
      setHasMore(false);
      setSearching(false);
      setError('开始日期不能晚于结束日期');
      return;
    }
    if (!hasFilter) {
      setResults(null);
      setHasMore(false);
      setSearching(false);
      setError(null);
      return;
    }
    let alive = true;
    setSearching(true);
    const url = buildSearchUrl(effectiveScope, chatId, cleanQuery, bounds.since, bounds.until);
    const timer = setTimeout(async () => {
      try {
        const found = await authed<ChatMessage[]>(url);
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
  }, [cleanQuery, effectiveScope, chatId, bounds.since, bounds.until, bounds.invalid, hasFilter, authed]);

  const loadMore = async () => {
    if (!hasFilter || bounds.invalid || !results?.length || loadingMore || !hasMore) return;
    const oldestId = results[results.length - 1].id;
    setLoadingMore(true);
    try {
      const url = buildSearchUrl(effectiveScope, chatId, cleanQuery, bounds.since, bounds.until, oldestId);
      const more = await authed<ChatMessage[]>(url);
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
    if (msg.chat_id !== chatId || !jump) {
      onOpenChatMessage?.(msg.chat_id, msg.id, cleanQuery);
      onClose();
      return;
    }
    setJumpingId(msg.id);
    onHighlight?.(cleanQuery);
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

  const tokens = searchTokens(cleanQuery);
  const presets: {id: TimePreset; label: string}[] = [
    {id: 'all', label: '全部时间'},
    {id: 'today', label: '今天'},
    {id: '7d', label: '近 7 天'},
    {id: '30d', label: '近 30 天'},
    {id: 'custom', label: '自定义'},
  ];

  const selectPreset = (next: TimePreset) => {
    setPreset(next);
    if (next === 'custom' && !fromDate && !toDate) {
      const today = localDateString(new Date());
      setFromDate(today);
      setToDate(today);
    }
  };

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
            {effectiveScope === 'all' ? '全局搜索' : '聊天记录'}
            <span className="ml-1.5 text-sm font-normal text-slate-500">
              {effectiveScope === 'all' ? '全部会话' : chatTitle}
            </span>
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
        <div className="space-y-2 border-b border-slate-100 px-4 py-3">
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
          {chatId !== null && (
            <div role="tablist" aria-label="搜索范围" className="grid grid-cols-2 gap-1 rounded-lg bg-slate-100 p-0.5">
              {(
                [
                  {id: 'chat', label: '当前会话'},
                  {id: 'all', label: '全部会话'},
                ] as const
              ).map((item) => {
                const active = effectiveScope === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    onClick={() => setScope(item.id)}
                    className={`cursor-pointer rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
                      active ? 'bg-white text-slate-900 shadow-xs' : 'text-slate-600 hover:text-slate-900'
                    }`}
                  >
                    {item.label}
                  </button>
                );
              })}
            </div>
          )}
          <div className="flex flex-wrap items-center gap-1" role="group" aria-label="时间范围">
            {presets.map((p) => {
              const active = preset === p.id;
              return (
                <button
                  key={p.id}
                  type="button"
                  aria-pressed={active}
                  onClick={() => selectPreset(p.id)}
                  className={`cursor-pointer rounded-full px-2.5 py-1 text-xs transition-colors ${
                    active
                      ? 'bg-slate-900 font-medium text-white'
                      : 'bg-slate-100 text-slate-600 hover:bg-slate-200/80 hover:text-slate-900'
                  }`}
                >
                  {p.label}
                </button>
              );
            })}
          </div>
          {preset === 'custom' && (
            <div className="flex items-center gap-1.5 pt-0.5">
              <input
                type="date"
                value={fromDate}
                max={toDate || undefined}
                onChange={(e) => setFromDate(e.target.value)}
                aria-label="开始日期"
                className="min-w-0 flex-1 rounded-lg border border-slate-200 bg-slate-50 px-2 py-1 text-xs text-slate-800 outline-none focus:border-indigo-400 focus:bg-white"
              />
              <span className="shrink-0 text-xs text-slate-400">至</span>
              <input
                type="date"
                value={toDate}
                min={fromDate || undefined}
                onChange={(e) => setToDate(e.target.value)}
                aria-label="结束日期"
                className="min-w-0 flex-1 rounded-lg border border-slate-200 bg-slate-50 px-2 py-1 text-xs text-slate-800 outline-none focus:border-indigo-400 focus:bg-white"
              />
              {(fromDate || toDate) && (
                <button
                  type="button"
                  onClick={() => {
                    setFromDate('');
                    setToDate('');
                  }}
                  aria-label="清空日期"
                  className="shrink-0 cursor-pointer rounded-md px-1.5 py-1 text-xs text-slate-500 hover:bg-slate-100 hover:text-slate-900"
                >
                  清空
                </button>
              )}
            </div>
          )}
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-3 pt-2 pb-4">
          <Notice tone="error">{error}</Notice>
          {miss && <Notice tone="error">那条消息加载不出来了，可能已被删除或撤回。</Notice>}
          {results === null ? (
            hasFilter && !bounds.invalid ? (
              <Loading />
            ) : (
              <p className="py-10 text-center text-sm text-slate-500">
                {effectiveScope === 'all'
                  ? '输入关键词或选择时间范围，跨全部会话检索历史消息与附件'
                  : '按内容关键词、附件名或时间范围搜索本会话的历史消息'}
              </p>
            )
          ) : results.length === 0 ? (
            <p className="py-10 text-center text-sm text-slate-500">
              {cleanQuery ? `没有匹配「${cleanQuery}」的历史消息` : '所选时间范围内暂无消息'}
            </p>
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
                            {effectiveScope === 'all' && msg.chat_title && (
                              <span className="max-w-[9rem] shrink-0 truncate rounded bg-slate-200/80 px-1.5 py-0.5 text-[11px] font-medium text-slate-700">
                                {msg.chat_title}
                              </span>
                            )}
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
