/**
 * @fileoverview Chats: conversation list plus the active conversation, with
 * streaming bot replies, tool activity, attachments and interrupts.
 */
import {createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState} from 'react';
import type {ClipboardEvent, DragEvent, KeyboardEvent, MutableRefObject, ReactNode} from 'react';
import {Link, useNavigate, useParams} from 'react-router';

import {useAuth} from '../auth';
import {copyText} from '../clipboard';
import {loadDraft, saveDraft} from '../drafts';
import {BypassButton, MessageCard} from '../components/Approvals';
import {BrandMark} from '../components/BrandMark';
import {ContextControl} from '../components/ContextControl';
import {DownloadButton} from '../components/DownloadButton';
import {MemoryButton} from '../components/MemoryPanel';
import {MessageSearch} from '../components/MessageSearch';
import {ImagePreview} from '../components/ImagePreview';
import {RevealButton} from '../components/RevealButton';
import {Icon} from '../components/icons';
import {hasOpenUI, Markdown} from '../components/Markdown';
import {RunTrace, Spinner} from '../components/RunTrace';
import {MAX_SHARE, ShareDialog} from '../components/ShareDialog';
import {Button, EmptyState, Loading, Modal, Notice, SearchField} from '../components/ui';
import {useApi} from '../hooks';
import {useRealtime, useRealtimeReconnect, type RealtimeEvent} from '../realtime';
import {UnreadBadge, useChats, useResync} from '../unread';
import type {Bot, Chat, ChatDetail, ChatMessage, QuoteRef} from '../types';
import {BotAvatar} from './BotsPage';

/** Formats a timestamp as a short local time or date. */
function shortTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const today = new Date().toDateString() === d.toDateString();
  return today
    ? d.toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'})
    : d.toLocaleDateString([], {month: 'numeric', day: 'numeric'});
}

/** Placeholder avatar for chats without one (groups, humans). */
export function InitialAvatar({name, size = 40}: {name: string; size?: number}) {
  return (
    <span
      aria-hidden
      className="flex shrink-0 items-center justify-center rounded-full bg-indigo-100 font-medium text-indigo-700"
      style={{width: size, height: size, fontSize: size * 0.4}}
    >
      {name.slice(0, 1).toUpperCase()}
    </span>
  );
}

function ChatAvatar({chat, size = 40}: {chat: Pick<Chat, 'avatar_url' | 'title'>; size?: number}) {
  return chat.avatar_url ? (
    <BotAvatar bot={{avatar_url: chat.avatar_url, name: chat.title}} size={size} />
  ) : (
    <InitialAvatar name={chat.title || '#'} size={size} />
  );
}

/** Picker that opens a DM with a usable bot. */
function NewDmModal({open, onClose}: {open: boolean; onClose(): void}) {
  const {authed} = useAuth();
  const navigate = useNavigate();
  const bots = useApi<Bot[]>(open ? '/api/bots?scope=usable' : null);
  const [error, setError] = useState<string | null>(null);

  const start = async (bot: Bot) => {
    try {
      const chat = await authed<ChatDetail>('/api/chats', {body: {bot_id: bot.id}});
      onClose();
      navigate(`/chats/${chat.id}`);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <Modal open={open} title="和 Bot 私聊" onClose={onClose}>
      <Notice tone="error">{error ?? bots.error}</Notice>
      {!bots.data ? (
        <Loading />
      ) : bots.data.length === 0 ? (
        <EmptyState title="还没有可用的 Bot">
          去 <Link to="/bots/new" className="text-indigo-600 underline" onClick={onClose}>创建一个</Link>，或在市场里 Fork。
        </EmptyState>
      ) : (
        <ul className="-mx-2 max-h-[60vh] overflow-y-auto">
          {bots.data.map((b) => (
            <li key={b.id}>
              <button
                type="button"
                onClick={() => start(b)}
                className="flex w-full cursor-pointer items-center gap-3 rounded-lg px-2 py-2 text-left hover:bg-slate-50"
              >
                <BotAvatar bot={b} size={36} />
                <span className="min-w-0">
                  <span className="block truncate text-sm font-medium">{b.name}</span>
                  <span className="block truncate text-xs text-slate-500">{b.description || b.harness}</span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </Modal>
  );
}

type ChatFilter = 'all' | 'unread' | 'group' | 'dm';

/** Conversation list with unread counts; refreshes on realtime activity. */
function ChatList({activeId, extraActions}: {activeId: number | null; extraActions?: ReactNode}) {
  const shared = useChats();
  const own = useApi<Chat[]>(shared ? null : '/api/chats');
  const chats = shared?.chats ?? own;
  const [picking, setPicking] = useState(false);
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<ChatFilter>('all');
  const {reload} = chats;
  useRealtime((e) => {
    if (shared) return;
    if (e.type === 'message.created' || e.type === 'chat.updated' || e.type === 'chat.removed') reload();
  });
  useEffect(() => {
    if (activeId !== null) reload();
  }, [activeId, reload]);

  const unreadCount = (chats.data ?? []).filter((c) => c.unread > 0 && c.id !== activeId).length;
  const q = query.trim().toLowerCase();
  const shown = chats.data?.filter((c) => {
    if (filter === 'unread' && (c.unread === 0 || c.id === activeId)) return false;
    if (filter === 'group' && c.kind !== 'group') return false;
    if (filter === 'dm' && c.kind !== 'dm') return false;
    if (!q) return true;
    return [c.title, c.last_message, c.project_name].some((t) => t?.toLowerCase().includes(q));
  });

  const filters: {id: ChatFilter; label: string}[] = [
    {id: 'all', label: '全部'},
    {id: 'unread', label: unreadCount > 0 ? `未读 ${unreadCount}` : '未读'},
    {id: 'group', label: '群聊'},
    {id: 'dm', label: '私聊'},
  ];

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between gap-2 px-4 pt-3 pb-2">
        <h1 className="text-lg font-semibold">聊天</h1>
        <div className="flex items-center gap-1">
          {extraActions}
          <Button size="sm" variant="primary" onClick={() => setPicking(true)}>
            <Icon name="plus" size={16} />
            私聊
          </Button>
        </div>
      </div>
      {Boolean(chats.data?.length) && (
        <>
          <SearchField
            label="搜索会话"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            className="mx-3 mb-2 bg-white"
          />
          <div role="tablist" aria-label="会话筛选" className="mx-3 mb-2 flex gap-1">
            {filters.map((f) => {
              const on = filter === f.id;
              return (
                <button
                  key={f.id}
                  type="button"
                  role="tab"
                  aria-selected={on}
                  onClick={() => setFilter(f.id)}
                  className={`flex-1 cursor-pointer rounded-full px-2 py-1 text-xs font-medium transition-colors ${
                    on
                      ? 'bg-slate-900 text-white'
                      : 'text-slate-600 hover:bg-slate-200/60 hover:text-slate-900'
                  }`}
                >
                  {f.label}
                </button>
              );
            })}
          </div>
        </>
      )}
      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
        <Notice tone="error">{chats.error}</Notice>
        {!chats.data ? (
          <Loading />
        ) : chats.data.length === 0 ? (
          <div className="p-4">
            <EmptyState title="还没有会话">点右上角「私聊」开始和 Bot 对话。</EmptyState>
          </div>
        ) : shown?.length === 0 ? (
          <p className="px-3 py-6 text-center text-sm text-slate-500">
            {q ? `没有匹配「${query.trim()}」的会话` : filter === 'unread' ? '没有未读会话' : '该分类下暂无会话'}
          </p>
        ) : (
          <ul className="space-y-0.5">
            {shown?.map((c) => (
              <li key={c.id}>
                <Link
                  to={`/chats/${c.id}`}
                  aria-current={c.id === activeId ? 'page' : undefined}
                  className={`flex cursor-pointer items-center gap-3 rounded-2xl px-2.5 py-2.5 transition-colors ${
                    c.id === activeId ? 'bg-slate-200/70' : 'hover:bg-slate-100'
                  }`}
                >
                  <ChatAvatar chat={c} size={44} />
                  <span className="min-w-0 flex-1">
                    <span className="flex items-baseline justify-between gap-2">
                      <span className="truncate text-[15px] text-slate-900">
                        {c.title}
                        {c.kind === 'group' && c.project_name && (
                          <span className="ml-1.5 text-xs font-normal text-slate-500">{c.project_name}</span>
                        )}
                      </span>
                      <span className="shrink-0 text-xs text-slate-500">{shortTime(c.updated_at)}</span>
                    </span>
                    <span className="mt-0.5 flex items-center justify-between gap-2">
                      {c.busy ? (
                        <span className="inline-flex min-w-0 items-center gap-1.5 text-sm text-slate-700">
                          <Spinner className="size-3" />
                          <span className="truncate">正在回复…</span>
                        </span>
                      ) : (
                        <span
                          className={`truncate text-sm ${c.unread > 0 && c.id !== activeId ? 'font-medium text-slate-800' : 'text-slate-500'}`}
                        >
                          {c.last_message || ' '}
                        </span>
                      )}
                      {c.id !== activeId && <UnreadBadge count={c.unread} />}
                    </span>
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </div>
      <NewDmModal open={picking} onClose={() => setPicking(false)} />
    </div>
  );
}

type AttachmentInfo = NonNullable<ChatMessage['meta']['attachments']>[number];

/** Images, videos and file chips of a message; `href` gives each file's URL (with a query string). */
export function AttachmentList({
  files,
  href: hrefFor,
  chatId,
}: {
  files: AttachmentInfo[];
  href(id: number): string;
  /** Given only where the viewer may act on the chat (share pages omit it). */
  chatId?: number;
}) {
  if (files.length === 0) return null;
  return (
    <ul className="mt-1.5 flex flex-wrap gap-1.5">
      {files.map((f) => {
        const href = hrefFor(f.id);
        const save = `${href}&download=1`;
        const reveal = (variant: 'plain' | 'overlay' | 'lightbox') =>
          chatId ? (
            <RevealButton chatId={chatId} attachmentId={f.id} filename={f.filename} variant={variant} />
          ) : null;
        return (
          <li key={f.id} className={f.content_type.startsWith('video/') ? 'w-full' : undefined}>
            {f.content_type.startsWith('image/') ? (
              <ImagePreview
                src={href}
                alt={f.filename}
                className="max-h-48"
                downloadHref={save}
                action={(variant) => reveal(variant)}
              />
            ) : f.content_type.startsWith('video/') ? (
              <div className="w-full max-w-md">
                <video
                  src={href}
                  controls
                  preload="metadata"
                  playsInline
                  aria-label={f.filename}
                  className="max-h-80 w-full rounded-lg border border-slate-200 bg-black"
                />
                <div className="mt-1 flex items-center gap-1 text-xs text-slate-600">
                  <span className="min-w-0 flex-1 truncate" title={f.filename}>
                    {f.filename}
                  </span>
                  {reveal('plain')}
                  <DownloadButton href={save} filename={f.filename} />
                </div>
              </div>
            ) : (
              <span className="inline-flex max-w-full items-center rounded-md border border-slate-200 bg-white text-xs text-slate-700">
                <a
                  href={href}
                  target="_blank"
                  rel="noreferrer"
                  title={`打开 ${f.filename}`}
                  className="inline-flex min-w-0 cursor-pointer items-center gap-1 rounded-l-md py-1 pr-1 pl-2 hover:bg-slate-50"
                >
                  <Icon name="clip" size={14} />
                  <span className="truncate">{f.filename}</span>
                </a>
                {reveal('plain')}
                <DownloadButton href={save} filename={f.filename} />
              </span>
            )}
          </li>
        );
      })}
    </ul>
  );
}

function Attachments({msg, token}: {msg: ChatMessage; token: string | null}) {
  return (
    <AttachmentList
      files={msg.meta.attachments ?? []}
      chatId={msg.chat_id}
      href={(id) => `/api/chats/${msg.chat_id}/attachments/${id}?token=${encodeURIComponent(token ?? '')}`}
    />
  );
}

/** One-line summary of a message for quote previews. */
export function excerpt(msg: Pick<ChatMessage, 'content' | 'meta'>, max = 200): string {
  let text = msg.content.split(/\s+/).filter(Boolean).join(' ');
  if (!text && msg.meta.attachments?.length) text = `[附件] ${msg.meta.attachments.map((a) => a.filename).join('、')}`;
  return text.length > max ? `${text.slice(0, max)}…` : text;
}

/** Scrolls the message list to a message, loading older pages if needed; false when it is gone. */
const JumpToMessage = createContext<(id: number) => Promise<boolean>>(async () => false);

/** The quoted message shown inside the quoting bubble; jumps to the original. */
function QuoteBlock({quote, inverted = false}: {quote: QuoteRef; inverted?: boolean}) {
  const jumpTo = useContext(JumpToMessage);
  const [missing, setMissing] = useState(false);
  const [busy, setBusy] = useState(false);
  const jump = async () => {
    setBusy(true);
    try {
      setMissing(!(await jumpTo(quote.id)));
    } catch {
      setMissing(true);
    } finally {
      setBusy(false);
    }
  };
  return (
    <button
      type="button"
      onClick={jump}
      disabled={busy}
      aria-busy={busy}
      aria-label={`查看 ${quote.sender_name} 的原消息`}
      className={`mb-1.5 block w-full max-w-full cursor-pointer border-l-2 pl-2 text-left text-xs ${
        inverted
          ? 'border-white/40 text-white/80 hover:border-white/70 hover:text-white'
          : 'border-slate-300 text-slate-600 hover:border-slate-500 hover:text-slate-800'
      }`}
    >
      <span className="line-clamp-2 break-words">
        <span className="font-medium">{quote.sender_name}：</span>
        {quote.excerpt}
      </span>
      {missing && (
        <span role="status" className={`mt-0.5 block ${inverted ? 'text-white/80' : 'text-slate-500'}`}>
          原消息已不在此会话中
        </span>
      )}
    </button>
  );
}

/** Whether a message can be put in a share link (finished text with something in it). */
export function shareable(msg: ChatMessage): boolean {
  return msg.kind === 'text' && msg.status !== 'streaming' && Boolean(msg.content.trim() || msg.meta.attachments?.length);
}

/** How long after sending a message can still be recalled; matches the server. */
const RECALL_MS = 24 * 3600 * 1000;

/** Whether a message is still inside the recall window. */
function recallOpen(msg: ChatMessage): boolean {
  return Date.now() - new Date(msg.created_at).getTime() < RECALL_MS;
}

/** One-click copy button for a message's text, with brief check feedback. */
export function CopyMessageButton({
  text,
  sender,
  className,
}: {
  text: string;
  sender: string;
  className: string;
}) {
  const [copied, setCopied] = useState(false);
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);

  const copy = async () => {
    if (!(await copyText(text))) return;
    setCopied(true);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setCopied(false), 1500);
  };

  return (
    <button
      type="button"
      onClick={() => void copy()}
      aria-label={copied ? '已复制' : `复制 ${sender} 的消息`}
      title={copied ? '已复制' : '复制'}
      className={`${className} ${copied ? '!opacity-100 !text-emerald-600' : ''}`}
    >
      <Icon name={copied ? 'check' : 'copy'} size={16} />
    </button>
  );
}

/** Renders one message; `renderCard` handles approval/draft cards. */
export function MessageItem({
  msg,
  mine,
  avatar,
  renderCard,
  onQuote,
  onSelect,
  onStopBot,
  selecting = false,
  selected = false,
  showSender = true,
}: {
  msg: ChatMessage;
  mine: boolean;
  avatar?: string | null;
  renderCard?(msg: ChatMessage): ReactNode;
  onQuote?(msg: ChatMessage): void;
  /** Starts selecting with this message, or toggles it while selecting. */
  onSelect?(msg: ChatMessage): void;
  /** Stops one specific streaming bot (used in group chats). */
  onStopBot?(botId: number): void;
  /** Selection mode: rows toggle on click and hover actions are hidden. */
  selecting?: boolean;
  selected?: boolean;
  /** Shows the bot's avatar and name; off in a one-on-one chat, where the header says who it is. */
  showSender?: boolean;
}) {
  const {token, authed} = useAuth();
  if (msg.kind === 'system') {
    return <p className="py-3 text-center text-sm text-slate-500">{msg.content}</p>;
  }
  if (msg.kind === 'recalled') {
    return (
      <p id={`msg-${msg.id}`} className="py-2 text-center text-sm text-slate-500" data-testid="recalled">
        {mine ? '你' : msg.sender_name} 撤回了一条消息
      </p>
    );
  }
  if (msg.kind !== 'text') {
    return <div className="py-1">{renderCard ? renderCard(msg) : <MessageCard msg={msg} />}</div>;
  }
  const streaming = msg.status === 'streaming';
  // Charts need room, so replies with an OpenUI block use the full width (still in a bubble).
  const wide = !mine && hasOpenUI(msg.content);
  const copyable = !selecting && !streaming && Boolean(msg.content.trim());
  const quotable = !selecting && onQuote && !streaming && (msg.content.trim() || msg.meta.attachments?.length);
  const pickable = Boolean(onSelect) && shareable(msg);
  const recallable = !selecting && mine && msg.user_id !== null && !streaming && recallOpen(msg);
  const recall = async () => {
    if (!window.confirm('撤回这条消息？所有人都将看不到它，附件也会删除。已经读过它的 bot 仍记得内容。')) return;
    try {
      await authed(`/api/chats/${msg.chat_id}/messages/${msg.id}/recall`, {method: 'POST'});
    } catch (e) {
      window.alert(e instanceof Error ? e.message : '撤回失败，请稍后再试');
    }
  };
  const hasActions = Boolean(copyable || quotable || recallable || (!selecting && pickable));
  // Actions sit in a compact row right below each bubble (aligned with it) so
  // they never collide with the previous message and leave full width on phones.
  const actionClass = `shrink-0 cursor-pointer rounded-full p-1 text-slate-400 hover:bg-slate-200/80 hover:text-slate-700 focus-visible:opacity-100 sm:opacity-0 sm:group-hover:opacity-100`;
  const actions = (
    <>
      {copyable && <CopyMessageButton text={msg.content} sender={msg.sender_name} className={actionClass} />}
      {quotable && (
        <button
          type="button"
          onClick={() => onQuote(msg)}
          aria-label={`引用 ${msg.sender_name} 的消息`}
          title="引用"
          className={actionClass}
        >
          <Icon name="quote" size={16} />
        </button>
      )}
      {recallable && (
        <button type="button" onClick={recall} aria-label="撤回这条消息" title="撤回" className={actionClass}>
          <Icon name="undo" size={16} />
        </button>
      )}
      {!selecting && pickable && (
        <button
          type="button"
          onClick={() => onSelect?.(msg)}
          aria-label={`选择 ${msg.sender_name} 的消息以分享`}
          title="多选分享"
          className={actionClass}
        >
          <Icon name="listCheck" size={16} />
        </button>
      )}
    </>
  );
  const row = (
    <div
      id={`msg-${msg.id}`}
      className={`group flex min-w-0 flex-1 gap-2 sm:gap-2.5 rounded-lg py-0.5 transition-colors ${mine ? 'flex-row-reverse' : ''} ${selecting ? 'pointer-events-none' : ''}`}
    >
      {!mine &&
        showSender &&
        (avatar ? (
          <BotAvatar bot={{avatar_url: avatar, name: msg.sender_name}} size={32} />
        ) : (
          <InitialAvatar name={msg.sender_name} size={32} />
        ))}
      <div
        className={`flex min-w-0 flex-col ${mine ? 'items-end' : 'items-start'} ${wide ? 'w-full' : 'max-w-full sm:max-w-[75%]'}`}
      >
        {!mine && showSender && (
          <div className="mb-1 ml-1 flex items-center gap-2">
            <span className="text-xs text-slate-500">{msg.sender_name}</span>
            {streaming && msg.bot_id !== null && onStopBot && (
              <button
                type="button"
                onClick={() => onStopBot(msg.bot_id!)}
                aria-label={`停止 ${msg.sender_name}`}
                title={`停止 ${msg.sender_name}`}
                className="inline-flex cursor-pointer items-center gap-1 rounded-full border border-slate-200 bg-white px-2 py-0.5 text-[11px] font-medium text-slate-600 transition hover:border-red-200 hover:bg-red-50 hover:text-red-700"
              >
                <Icon name="stop" size={10} />
                停止
              </button>
            )}
          </div>
        )}
        <div
          className={`min-w-0 max-w-full rounded-3xl ${
            mine
              ? 'bg-slate-900 px-3.5 py-2 text-white sm:px-4 sm:py-2.5'
              : `bg-slate-100 px-3.5 py-2 text-slate-900 sm:px-4 sm:py-2.5 ${wide ? 'w-full' : ''}`
          }`}
        >
          {msg.meta.quote && <QuoteBlock quote={msg.meta.quote} inverted={mine} />}
          {msg.meta.compact && (
            <span className="mb-1.5 inline-flex items-center gap-1 rounded-full bg-white px-2 py-0.5 text-xs text-slate-600" data-testid="compact-label">
              <Icon name="newTopic" size={12} />
              上下文摘要
            </span>
          )}
          {!mine && <RunTrace msg={msg} />}
          {mine ? (
            <p className="whitespace-pre-wrap break-words text-[15px] leading-relaxed">{msg.content}</p>
          ) : msg.content ? (
            <>
              <Markdown streaming={streaming}>{msg.content}</Markdown>
              {streaming && <span aria-hidden className="ml-0.5 inline-block h-4 w-1.5 animate-pulse rounded-sm bg-slate-400 align-text-bottom" />}
            </>
          ) : null}
          <Attachments msg={msg} token={token} />
        </div>
        {msg.status === 'error' && (
          <span role="alert" className="mt-1 text-xs text-red-700">
            出错了：{msg.meta.error ?? '未知错误'}
          </span>
        )}
        {msg.status === 'interrupted' && (
          <span className="mt-1 text-xs text-slate-500">已中断{msg.meta.error && msg.meta.error !== 'interrupted' ? `：${msg.meta.error}` : ''}</span>
        )}
        {hasActions && (
          <div className={`mt-1 flex items-center gap-1 ${mine ? 'mr-1 self-end' : 'ml-1 self-start'}`}>
            {msg.created_at && (
              <time
                dateTime={msg.created_at}
                title={new Date(msg.created_at).toLocaleString('zh-CN')}
                className="px-1 text-[11px] tabular-nums text-slate-400 opacity-0 transition-opacity group-hover:opacity-100"
              >
                {shortTime(msg.created_at)}
              </time>
            )}
            {actions}
          </div>
        )}
      </div>
    </div>
  );
  if (!selecting) return row;
  return (
    <label
      className={`-mx-2 flex items-start gap-2 rounded-lg px-2 ${pickable ? 'cursor-pointer hover:bg-slate-100' : 'opacity-60'} ${selected ? 'bg-indigo-50 hover:bg-indigo-50' : ''}`}
    >
      <input
        type="checkbox"
        checked={selected}
        disabled={!pickable}
        onChange={() => onSelect?.(msg)}
        aria-label={`选择 ${msg.sender_name} 的消息`}
        className="mt-3 size-4 shrink-0 cursor-pointer accent-indigo-600 disabled:cursor-not-allowed"
      />
      {row}
    </label>
  );
}

type Pending = {id: number; filename: string};

/**
 * Gives a pasted screenshot a distinct name; browsers call every one of them
 * "image.png", so several in one message would be indistinguishable.
 * @param file File from the clipboard.
 * @return The file, renamed when it carries the browser's generic name.
 */
export function namePasted(file: File): File {
  if (!/^image\.\w+$/i.test(file.name)) return file;
  const ext = file.name.split('.').pop()?.toLowerCase() ?? 'png';
  const d = new Date();
  const pad = (n: number) => String(n).padStart(2, '0');
  const stamp = `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}`;
  const suffix = Math.random().toString(36).slice(2, 6);
  return new File([file], `pasted-${stamp}-${suffix}.${ext}`, {type: file.type});
}

/** An active (running or queued) bot that can be stopped individually. */
export interface BusyBot {
  id: number;
  name: string;
  avatar_url?: string | null;
  queued?: boolean;
}

/** Message input with attachments, Enter-to-send and a single- or multi-bot stop button. */
export function Composer({
  chatId,
  busy,
  busyBots,
  onSent,
  onStop,
  placeholder = '输入消息，Enter 发送，Shift+Enter 换行',
  mentions = [],
  inputRef,
  value: controlled,
  onChange,
  quote = null,
  onQuoteClear,
}: {
  chatId: number;
  busy: boolean;
  /** Active bots in a group chat; when >1, clicking Stop opens a picker to stop one or all. */
  busyBots?: BusyBot[];
  onSent(msg: ChatMessage): void;
  onStop(botId?: number): void;
  placeholder?: string;
  mentions?: number[];
  inputRef?: React.RefObject<HTMLTextAreaElement | null>;
  value?: string;
  onChange?(v: string): void;
  /** Message being quoted by the next send. */
  quote?: ChatMessage | null;
  onQuoteClear?(): void;
}) {
  const {authed, user} = useAuth();
  const [initial] = useState(() => loadDraft(user?.id, chatId));
  const [own, setOwn] = useState(initial.text);
  const text = controlled ?? own;
  const setText = onChange ?? setOwn;
  const [files, setFiles] = useState<Pending[]>(initial.files);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [stopMenuOpen, setStopMenuOpen] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const localRef = useRef<HTMLTextAreaElement>(null);
  const stopWrapRef = useRef<HTMLDivElement>(null);
  const area = inputRef ?? localRef;
  const multiBusy = (busyBots?.length ?? 0) > 1;
  const showStopMenu = stopMenuOpen && multiBusy;

  useEffect(() => {
    if (!showStopMenu) return;
    const onPointerDown = (e: MouseEvent) => {
      if (stopWrapRef.current && !stopWrapRef.current.contains(e.target as Node)) {
        setStopMenuOpen(false);
      }
    };
    const onKeyDown = (e: globalThis.KeyboardEvent) => {
      if (e.key === 'Escape') setStopMenuOpen(false);
    };
    document.addEventListener('mousedown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [showStopMenu]);

  // Keep the unsent message so leaving the chat does not lose it.
  useEffect(() => {
    saveDraft(user?.id, chatId, {text, files});
  }, [user?.id, chatId, text, files]);

  // Picking a message to quote moves the cursor to the input.
  useEffect(() => {
    if (quote) area.current?.focus();
  }, [quote, area]);

  useLayoutEffect(() => {
    const el = area.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 200)}px`;
  }, [text, area]);

  const [dragging, setDragging] = useState(false);

  const upload = async (list: FileList | File[] | null) => {
    if (!list?.length) return;
    setUploading(true);
    setError(null);
    try {
      for (const file of Array.from(list)) {
        const form = new FormData();
        form.append('file', file);
        const att = await authed<Pending>(`/api/chats/${chatId}/attachments`, {body: form});
        setFiles((fs) => [...fs, att]);
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setUploading(false);
      if (fileInput.current) fileInput.current.value = '';
    }
  };

  const send = async () => {
    if ((!text.trim() && files.length === 0) || uploading) return;
    setError(null);
    try {
      const msg = await authed<ChatMessage>(`/api/chats/${chatId}/messages`, {
        body: {content: text, attachment_ids: files.map((f) => f.id), mentions, ...(quote ? {quote_id: quote.id} : {})},
      });
      setText('');
      setFiles([]);
      onQuoteClear?.();
      onSent(msg);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  // Pasted screenshots and files copied in the file manager become
  // attachments. Clipboards from Word, Excel or a web page also carry a
  // picture of the selection next to its HTML; those paste as text.
  const onPaste = (e: ClipboardEvent<HTMLTextAreaElement>) => {
    const data = e.clipboardData;
    const pasted = Array.from(data.files);
    if (!pasted.length || data.types.includes('text/html')) return;
    e.preventDefault();
    void upload(pasted.map(namePasted));
  };

  const hasFiles = (e: DragEvent) => Array.from(e.dataTransfer.types).includes('Files');
  const onDragOver = (e: DragEvent<HTMLDivElement>) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = 'copy';
    setDragging(true);
  };
  const onDragLeave = (e: DragEvent<HTMLDivElement>) => {
    if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragging(false);
  };
  const onDrop = (e: DragEvent<HTMLDivElement>) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    setDragging(false);
    void upload(e.dataTransfer.files);
  };

  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Escape' && quote) {
      onQuoteClear?.();
    } else if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      void send();
    }
  };

  return (
    <div className="px-3 pt-2 pb-[max(0.75rem,env(safe-area-inset-bottom))]">
      <div
        onDragOver={onDragOver}
        onDragLeave={onDragLeave}
        onDrop={onDrop}
        className={`mx-auto max-w-3xl rounded-[28px] border bg-white p-2 transition focus-within:shadow-sm ${
          dragging ? 'border-indigo-400 ring-2 ring-indigo-100' : 'border-slate-200 focus-within:border-slate-300'
        }`}
      >
      {dragging && <p className="mb-1 px-2 text-xs text-indigo-700">松开即可添加附件</p>}
      {uploading && <p role="status" className="mb-1 px-2 text-xs text-slate-500">正在上传附件…</p>}
      {error && (
        <p role="alert" className="mb-1 text-xs text-red-700">
          {error}
        </p>
      )}
      {quote && (
        <div className="mb-1.5 flex items-start gap-2 rounded-xl bg-slate-100 py-1.5 pr-1 pl-3 text-xs text-slate-600">
          <Icon name="quote" size={13} className="mt-0.5 shrink-0 text-slate-500" />
          <p className="line-clamp-2 min-w-0 flex-1 break-words">
            <span className="font-medium text-slate-700">引用 {quote.sender_name}：</span>
            {excerpt(quote)}
          </p>
          <button
            type="button"
            aria-label="取消引用"
            onClick={onQuoteClear}
            className="cursor-pointer rounded p-0.5 text-slate-500 hover:bg-slate-200 hover:text-slate-800"
          >
            <Icon name="close" size={12} />
          </button>
        </div>
      )}
      {files.length > 0 && (
        <ul className="mb-1.5 flex flex-wrap gap-1.5">
          {files.map((f) => (
            <li key={f.id} className="inline-flex items-center gap-1 rounded-md bg-slate-100 py-0.5 pr-1 pl-2 text-xs text-slate-700">
              {f.filename}
              <button
                type="button"
                aria-label={`移除 ${f.filename}`}
                onClick={() => setFiles((fs) => fs.filter((x) => x.id !== f.id))}
                className="cursor-pointer rounded p-0.5 hover:bg-slate-200"
              >
                <Icon name="close" size={12} />
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className="flex items-end gap-2">
        <input ref={fileInput} type="file" multiple hidden onChange={(e) => upload(e.target.files)} />
        <button
          type="button"
          aria-label="添加附件"
          disabled={uploading}
          onClick={() => fileInput.current?.click()}
          className="flex size-10 shrink-0 cursor-pointer items-center justify-center rounded-full bg-slate-100 text-slate-600 transition-colors hover:bg-slate-200 hover:text-slate-900 disabled:cursor-wait"
        >
          <Icon name="plus" />
        </button>
        <textarea
          ref={area}
          rows={1}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={onKey}
          onPaste={onPaste}
          placeholder={placeholder}
          aria-label="消息"
          className="max-h-[200px] min-h-[40px] flex-1 resize-none bg-transparent px-1 py-2 text-base outline-none placeholder:text-slate-500 sm:text-[15px]"
        />
        {busy && (
          <div ref={stopWrapRef} className="relative shrink-0">
            {showStopMenu && busyBots && (
              <div
                role="menu"
                aria-label="选择要停止的 Bot"
                className="absolute right-0 bottom-full z-20 mb-2 w-64 overflow-hidden rounded-2xl border border-slate-200 bg-white p-1.5 shadow-xl"
              >
                <p className="px-2.5 pt-1 pb-1.5 text-[11px] font-medium text-slate-400">
                  选择要停止的 Bot
                </p>
                <div className="space-y-0.5">
                  {busyBots.map((bot) => (
                    <button
                      key={bot.id}
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        setStopMenuOpen(false);
                        onStop(bot.id);
                      }}
                      className="group/stop flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-2 py-1.5 text-left transition-colors hover:bg-slate-50"
                    >
                      {bot.avatar_url ? (
                        <BotAvatar bot={{avatar_url: bot.avatar_url, name: bot.name}} size={26} />
                      ) : (
                        <InitialAvatar name={bot.name} size={26} />
                      )}
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-medium text-slate-900">{bot.name}</span>
                        <span className="flex items-center gap-1 text-[11px] text-slate-500">
                          {bot.queued ? (
                            <>
                              <span aria-hidden className="size-1.5 rounded-full bg-slate-400" />
                              排队中
                            </>
                          ) : (
                            <>
                              <Spinner className="size-2.5" />
                              正在工作…
                            </>
                          )}
                        </span>
                      </span>
                      <span className="shrink-0 rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600 transition-colors group-hover/stop:bg-red-50 group-hover/stop:text-red-700">
                        停止
                      </span>
                    </button>
                  ))}
                </div>
                <div className="my-1 border-t border-slate-100" />
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setStopMenuOpen(false);
                    onStop();
                  }}
                  className="flex w-full cursor-pointer items-center justify-center gap-1.5 rounded-xl px-2.5 py-2 text-xs font-medium text-red-600 transition-colors hover:bg-red-50"
                >
                  <Icon name="stop" size={13} />
                  停止全部（{busyBots.length}）
                </button>
              </div>
            )}
            <button
              type="button"
              aria-label="停止"
              aria-haspopup={multiBusy ? 'menu' : undefined}
              aria-expanded={multiBusy ? showStopMenu : undefined}
              title={multiBusy ? `选择要停止的 Bot（${busyBots!.length} 个进行中）` : '停止'}
              onClick={() => {
                if (multiBusy) setStopMenuOpen((v) => !v);
                else if (busyBots?.length === 1) onStop(busyBots[0].id);
                else onStop();
              }}
              className={`relative flex size-10 shrink-0 cursor-pointer items-center justify-center rounded-full border transition-colors ${
                showStopMenu
                  ? 'border-slate-400 bg-slate-100 text-slate-900'
                  : 'border-slate-300 text-slate-700 hover:bg-slate-100'
              }`}
            >
              <Icon name="stop" />
              {multiBusy && (
                <span
                  aria-hidden
                  className="absolute -top-1 -right-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-slate-900 px-1 text-[10px] font-semibold tabular-nums text-white ring-2 ring-white"
                >
                  {busyBots!.length}
                </span>
              )}
            </button>
          </div>
        )}
        <button
          type="button"
          aria-label="发送"
          onClick={send}
          disabled={(!text.trim() && files.length === 0) || uploading}
          className="flex size-10 shrink-0 cursor-pointer items-center justify-center rounded-full bg-slate-900 text-white transition-colors hover:bg-slate-700 disabled:cursor-not-allowed disabled:bg-slate-200 disabled:text-slate-500"
        >
          <Icon name="send" />
        </button>
      </div>
      </div>
    </div>
  );
}

const NONE: number[] = [];

/**
 * Keeps a chat's messages and busy bots in sync with the server.
 * @param initialQueued Busy bots that are still waiting for their turn.
 * @return Messages, busy and queued bot ids, and helpers to page and append.
 */
export function useChatStream(chatId: number, initialBusy: number[], initialQueued: number[] = NONE) {
  const {authed} = useAuth();
  const [messages, setMessages] = useState<ChatMessage[] | null>(null);
  const [busy, setBusy] = useState<number[]>(initialBusy);
  const [queued, setQueued] = useState<number[]>(initialQueued);
  const [hasMore, setHasMore] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => setBusy(initialBusy), [initialBusy]);
  useEffect(() => setQueued(initialQueued), [initialQueued]);
  const [epoch, setEpoch] = useState(0);

  useEffect(() => {
    let live = true;
    if (epoch === 0) setMessages(null);
    authed<ChatMessage[]>(`/api/chats/${chatId}/messages?limit=50`).then(
      (rows) => {
        if (!live) return;
        // On a resync keep older pages already loaded above the latest 50.
        setMessages((ms) => (epoch && ms ? [...ms.filter((m) => m.id < (rows[0]?.id ?? 0)), ...rows] : rows));
        if (!epoch) setHasMore(rows.length === 50);
      },
      (e: Error) => live && setError(e.message),
    );
    authed(`/api/chats/${chatId}/read`, {method: 'POST'}).catch(() => undefined);
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chatId, epoch]);
  useEffect(() => setEpoch(0), [chatId]);

  const upsert = useCallback((msg: ChatMessage) => {
    setMessages((ms) => {
      if (!ms) return ms;
      const i = ms.findIndex((m) => m.id === msg.id);
      if (i === -1) return [...ms, msg].sort((a, b) => a.id - b.id);
      const next = ms.slice();
      next[i] = msg;
      return next;
    });
  }, []);

  const readTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const connected = useRealtime((e: RealtimeEvent) => {
    if (e.chat_id !== chatId && (e.message as ChatMessage | undefined)?.chat_id !== chatId) return;
    if (e.type === 'message.created' || e.type === 'message.updated') {
      const updated = e.message as ChatMessage;
      upsert(updated);
      // Streaming snapshots do not move the read cursor on the server, so only
      // mark read on new messages or when a streaming reply finishes.
      if (e.type === 'message.created' || updated.status !== 'streaming') {
        clearTimeout(readTimer.current);
        readTimer.current = setTimeout(() => {
          authed(`/api/chats/${chatId}/read`, {method: 'POST'}).catch(() => undefined);
        }, 800);
      }
    } else if (e.type === 'message.delta') {
      setMessages((ms) =>
        ms?.map((m) => (m.id === e.message_id ? {...m, content: m.content + String(e.text)} : m)) ?? ms,
      );
    } else if (e.type === 'message.thinking') {
      setMessages(
        (ms) =>
          ms?.map((m) =>
            m.id === e.message_id ? {...m, meta: {...m.meta, thinking: (m.meta.thinking ?? '') + String(e.text)}} : m,
          ) ?? ms,
      );
    } else if (e.type === 'bot.status') {
      const id = Number(e.bot_id);
      const active = e.state === 'running' || e.state === 'queued';
      setBusy((b) => (active ? [...new Set([...b, id])] : b.filter((x) => x !== id)));
      setQueued((q) => (e.state === 'queued' ? [...new Set([...q, id])] : q.filter((x) => x !== id)));
    }
  });
  useEffect(() => () => clearTimeout(readTimer.current), []);
  const resync = useCallback(() => setEpoch((n) => n + 1), []);
  useResync(connected, resync);

  const loadOlder = async () => {
    if (!messages?.length) return;
    const rows = await authed<ChatMessage[]>(`/api/chats/${chatId}/messages?limit=50&before=${messages[0].id}`);
    setHasMore(rows.length === 50);
    setMessages((ms) => [...rows, ...(ms ?? [])]);
  };

  /**
   * Loads older pages until message `id` is in the list.
   * @return Whether the message exists in this chat.
   */
  const loadThrough = async (id: number): Promise<boolean> => {
    if (!messages?.length) return false;
    if (messages.some((m) => m.id === id)) return true;
    if (messages[0].id < id) return false;
    const pages: ChatMessage[][] = [];
    let before = messages[0].id;
    let more = hasMore;
    while (more && before > id) {
      const page = await authed<ChatMessage[]>(`/api/chats/${chatId}/messages?limit=200&before=${before}`);
      if (!page.length) break;
      pages.unshift(page);
      more = page.length === 200;
      before = page[0].id;
    }
    const rows = pages.flat();
    if (rows.length) {
      setHasMore(more);
      setMessages((ms) => [...rows, ...(ms ?? [])]);
    }
    return rows.some((m) => m.id === id);
  };

  return {messages, busy, queued, hasMore, error, upsert, loadOlder, loadThrough, connected};
}

/** Scrollable message list that sticks to the bottom while the user is there. */
export function MessageList({
  chatId,
  messages,
  hasMore,
  onLoadOlder,
  avatars,
  renderCard,
  onQuote,
  onStopBot,
  onLoadThrough,
  showSender = true,
  jumpRef,
}: {
  /** Chat the messages belong to; enables picking messages for a share link. */
  chatId?: number;
  messages: ChatMessage[];
  hasMore: boolean;
  onLoadOlder(): void;
  avatars: Map<number, string | null>;
  renderCard?(msg: ChatMessage): ReactNode;
  onQuote?(msg: ChatMessage): void;
  /** Stops one specific streaming bot (used in group chats). */
  onStopBot?(botId: number): void;
  /** Loads older messages until the given one is present; see `useChatStream`. */
  onLoadThrough?(id: number): Promise<boolean>;
  /** Shows bot avatars and names next to replies; see `MessageItem`. */
  showSender?: boolean;
  /** Receives the list's jump function, so the header search can use it. */
  jumpRef?: MutableRefObject<((id: number) => Promise<boolean>) | null>;
}) {
  const {user} = useAuth();
  const box = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  const [atBottom, setAtBottom] = useState(true);
  const last = messages[messages.length - 1];
  const [selected, setSelected] = useState<number[] | null>(null);
  const [sharing, setSharing] = useState(false);
  const selecting = selected !== null;

  useEffect(() => setSelected(null), [chatId]);
  useEffect(() => {
    if (!selecting) return;
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === 'Escape' && !sharing) setSelected(null);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [selecting, sharing]);

  const toggle = (msg: ChatMessage) =>
    setSelected((cur) => {
      if (cur === null) return [msg.id];
      if (cur.includes(msg.id)) return cur.filter((id) => id !== msg.id);
      return cur.length >= MAX_SHARE ? cur : [...cur, msg.id];
    });

  useLayoutEffect(() => {
    const el = box.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  }, [messages.length, last?.content, last?.status]);

  const jumpTo = async (id: number): Promise<boolean> => {
    // Leaving the bottom keeps newly loaded pages from snapping the list back down.
    stick.current = false;
    if (!document.getElementById(`msg-${id}`) && !(await onLoadThrough?.(id))) return false;
    // The loaded page renders on a later frame.
    for (let i = 0; i < 20; i++) {
      const el = document.getElementById(`msg-${id}`);
      if (el) {
        el.scrollIntoView?.({behavior: 'smooth', block: 'center'});
        el.classList.add('quote-flash');
        window.setTimeout(() => el.classList.remove('quote-flash'), 1200);
        return true;
      }
      await new Promise((r) => requestAnimationFrame(r));
    }
    return false;
  };
  useEffect(() => {
    if (!jumpRef) return;
    jumpRef.current = jumpTo;
    return () => {
      jumpRef.current = null;
    };
  });

  const scrollToBottom = () => {
    const el = box.current;
    if (!el) return;
    stick.current = true;
    setAtBottom(true);
    el.scrollTo?.({top: el.scrollHeight, behavior: 'smooth'}) ?? (el.scrollTop = el.scrollHeight);
  };

  return (
    <JumpToMessage.Provider value={jumpTo}>
    <div className="relative flex min-h-0 flex-1 flex-col">
    <div
      ref={box}
      onScroll={(e) => {
        const el = e.currentTarget;
        const near = el.scrollHeight - el.scrollTop - el.clientHeight < 120;
        stick.current = near;
        setAtBottom(near);
      }}
      className="min-h-0 flex-1 overflow-y-auto bg-white px-3 py-4 sm:px-6"
    >
      {hasMore && (
        <div className="mb-2 text-center">
          <Button size="sm" variant="ghost" onClick={onLoadOlder}>
            加载更早的消息
          </Button>
        </div>
      )}
      {messages.length === 0 && <p className="py-10 text-center text-sm text-slate-500">打个招呼吧</p>}
      {messages.map((m) => (
        <MessageItem
          key={m.id}
          msg={m}
          mine={m.user_id !== null && m.user_id === user?.id}
          avatar={m.bot_id ? avatars.get(m.bot_id) : null}
          renderCard={renderCard}
          onQuote={onQuote}
          onSelect={chatId === undefined ? undefined : toggle}
          onStopBot={onStopBot}
          selecting={selecting}
          selected={selected?.includes(m.id) ?? false}
          showSender={showSender}
        />
      ))}
    </div>
    {!atBottom && messages.length > 0 && (
      <button
        type="button"
        onClick={scrollToBottom}
        aria-label="回到底部"
        className="absolute right-4 bottom-3 z-10 inline-flex cursor-pointer items-center gap-1 rounded-full border border-slate-200 bg-white/95 px-3 py-1.5 text-xs font-medium text-slate-700 shadow-md backdrop-blur-xs transition hover:border-slate-300 hover:text-slate-900"
      >
        <Icon name="arrowDown" size={14} />
        回到底部
      </button>
    )}
    </div>
    {selecting && chatId !== undefined && (
      <div role="toolbar" aria-label="分享所选消息" className="flex items-center gap-2 border-t border-slate-200 bg-white px-3 py-2 sm:px-5">
        <p className="min-w-0 flex-1 truncate text-sm text-slate-700" aria-live="polite">
          已选 {selected.length} 条{selected.length >= MAX_SHARE ? `（最多 ${MAX_SHARE} 条）` : ''}
        </p>
        <Button size="sm" variant="ghost" onClick={() => setSelected(null)}>
          取消
        </Button>
        <Button size="sm" variant="primary" disabled={selected.length === 0} onClick={() => setSharing(true)}>
          <Icon name="link" size={14} />
          分享链接
        </Button>
      </div>
    )}
    {chatId !== undefined && (
      <ShareDialog
        open={sharing}
        chatId={chatId}
        messageIds={[...(selected ?? [])].sort((a, b) => a - b)}
        onClose={() => setSharing(false)}
        onCreated={() => setSelected(null)}
      />
    )}
    </JumpToMessage.Provider>
  );
}

/** How long the connection must stay down before the header says so. */
const BANNER_DELAY_MS = 8000;

/** Header shared by DM and group views. */
export function ChatHeader({
  chat,
  busy,
  queued = NONE,
  actions,
  connected = true,
}: {
  chat: ChatDetail;
  busy: number[];
  queued?: number[];
  actions?: ReactNode;
  connected?: boolean;
}) {
  const reconnect = useRealtimeReconnect();
  const active = chat.members.filter((m) => m.bot_id !== null && busy.includes(m.bot_id));
  const waiting = active.filter((m) => queued.includes(m.bot_id!));
  const working = active.filter((m) => !queued.includes(m.bot_id!));
  const status = [
    working.length > 0 ? `${working.map((m) => m.name).join('、')} 正在工作…` : '',
    waiting.length > 0 ? `${waiting.map((m) => m.name).join('、')} 排队中` : '',
  ]
    .filter(Boolean)
    .join(' · ');
  const seen = useRef(false);
  if (connected) seen.current = true;
  // Quick reconnects (a token refresh, a blip) are not worth a banner.
  const [lost, setLost] = useState(false);
  useEffect(() => {
    if (connected) {
      setLost(false);
      return;
    }
    const t = setTimeout(() => setLost(true), BANNER_DELAY_MS);
    return () => clearTimeout(t);
  }, [connected]);
  return (
    <>
    <div className="flex items-center gap-2.5 border-b border-slate-200 bg-white px-2 py-2.5 sm:px-5">
      <Link to="/chats" aria-label="返回会话列表" className="cursor-pointer rounded-md p-2 text-slate-600 hover:bg-slate-100 md:hidden">
        <Icon name="back" />
      </Link>
      <ChatAvatar chat={chat} size={32} />
      <div className="min-w-0 flex-1">
        <p className="truncate text-base font-medium leading-tight">{chat.title}</p>
        <p className={`flex items-center gap-1.5 truncate text-xs ${active.length > 0 ? 'text-slate-700' : 'text-slate-500'}`}>
          {active.length > 0 && <Spinner className="size-3" />}
          {active.length > 0
            ? status
            : chat.kind === 'group'
              ? `${chat.members.length} 位成员${chat.project_name ? ` · ${chat.project_name}` : ''}`
              : chat.project_name
                ? `项目 ${chat.project_name}`
                : '私聊'}
        </p>
      </div>
      {actions}
    </div>
    {!connected && lost && seen.current && (
      <p role="status" className="flex items-center justify-center gap-2 bg-amber-50 px-3 py-1 text-xs text-amber-800">
        <Spinner className="size-3 border-amber-200 border-t-amber-700" />
        <span>连接已断开，正在重连…运行状态可能不是最新</span>
        <button
          type="button"
          onClick={reconnect}
          className="cursor-pointer rounded bg-amber-100 px-1.5 py-0.5 font-medium text-amber-900 hover:bg-amber-200"
        >
          立即重连
        </button>
      </p>
    )}
    </>
  );
}

/** A direct conversation with one bot. */
function DmView({chat}: {chat: ChatDetail}) {
  const {authed, user} = useAuth();
  const navigate = useNavigate();
  const stream = useChatStream(chat.id, chat.busy_bot_ids, chat.queued_bot_ids);
  const avatars = useMemo(() => new Map(chat.members.filter((m) => m.bot_id).map((m) => [m.bot_id!, m.avatar_url])), [chat]);
  const [confirm, setConfirm] = useState(false);
  const [quote, setQuote] = useState<ChatMessage | null>(null);
  const [searching, setSearching] = useState(false);
  const jumpRef = useRef<((id: number) => Promise<boolean>) | null>(null);

  const remove = async () => {
    await authed(`/api/chats/${chat.id}`, {method: 'DELETE'});
    saveDraft(user?.id, chat.id, {text: '', files: []});
    navigate('/chats', {replace: true});
  };

  return (
    <div className="flex h-full flex-col">
      <ChatHeader
        chat={chat}
        busy={stream.busy}
        queued={stream.queued}
        connected={stream.connected}
        actions={
          <>
            <ContextControl chatId={chat.id} messages={stream.messages} busy={stream.busy.length > 0} />
            <MemoryButton chat={chat} />
            <BypassButton chatId={chat.id} />
            <Button
              size="sm"
              variant="ghost"
              onClick={() => setSearching(true)}
              aria-label="搜索聊天记录"
              title="搜索聊天记录"
            >
              <Icon name="search" size={16} />
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setConfirm(true)} aria-label="删除会话">
              <Icon name="close" size={16} />
            </Button>
          </>
        }
      />
      <Notice tone="error">{stream.error}</Notice>
      {stream.messages ? (
        <MessageList
          chatId={chat.id}
          messages={stream.messages}
          hasMore={stream.hasMore}
          onLoadOlder={stream.loadOlder}
          onLoadThrough={stream.loadThrough}
          avatars={avatars}
          onQuote={setQuote}
          showSender={false}
          jumpRef={jumpRef}
        />
      ) : (
        <div className="flex-1">
          <Loading />
        </div>
      )}
      {searching && (
        <MessageSearch
          chatId={chat.id}
          chatTitle={chat.title || '私聊'}
          jump={(id) => jumpRef.current?.(id) ?? Promise.resolve(false)}
          onClose={() => setSearching(false)}
        />
      )}
      <Composer
        chatId={chat.id}
        busy={stream.busy.length > 0}
        onSent={stream.upsert}
        onStop={() => authed(`/api/chats/${chat.id}/interrupt`, {body: {}}).catch(() => undefined)}
        quote={quote}
        onQuoteClear={() => setQuote(null)}
      />
      <Modal open={confirm} title="删除会话" onClose={() => setConfirm(false)}>
        <p className="text-sm text-slate-600">删除后聊天记录无法恢复。</p>
        <div className="mt-4 flex justify-end gap-2">
          <Button onClick={() => setConfirm(false)}>取消</Button>
          <Button variant="danger" onClick={remove}>
            删除
          </Button>
        </div>
      </Modal>
    </div>
  );
}

/** Loads and renders the conversation for the `:id` route param. */
function ChatPane({chatId, renderGroup}: {chatId: number; renderGroup?(chat: ChatDetail, reload: () => void): ReactNode}) {
  const chat = useApi<ChatDetail>(`/api/chats/${chatId}`);
  const {reload} = chat;
  const connected = useRealtime((e) => {
    if (e.type === 'chat.updated' && e.chat_id === chatId) reload();
  });
  useResync(connected, reload);
  if (chat.error) {
    return (
      <div className="p-6">
        <Notice tone="error">{chat.error}</Notice>
      </div>
    );
  }
  if (!chat.data || chat.data.id !== chatId) return <Loading />;
  if (chat.data.kind === 'group' && renderGroup) return <>{renderGroup(chat.data, reload)}</>;
  return <DmView key={chat.data.id} chat={chat.data} />;
}

/**
 * Two-pane chats page; on phones the list and the conversation are separate screens.
 * @param renderGroup Renders group chats (supplied by the groups module).
 * @param listActions Extra buttons beside "私聊" in the list header.
 */
export function ChatsPage({
  renderGroup,
  listActions,
}: {
  renderGroup?(chat: ChatDetail, reload: () => void): ReactNode;
  listActions?: ReactNode;
}) {
  const {id} = useParams();
  const chatId = id ? Number(id) : null;
  return (
    <div className="flex h-full">
      <section
        className={`w-full shrink-0 border-r border-slate-200 bg-slate-50 md:w-72 lg:w-80 ${chatId !== null ? 'hidden md:block' : ''}`}
      >
        <ChatList activeId={chatId} extraActions={listActions} />
      </section>
      <section className={`min-w-0 flex-1 bg-white ${chatId === null ? 'hidden md:block' : ''}`}>
        {chatId === null ? (
          <div className="flex h-full flex-col items-center justify-center p-8 text-center">
            <div className="flex size-12 items-center justify-center rounded-2xl bg-slate-100">
              <BrandMark size={28} />
            </div>
            <p className="mt-4 text-base font-medium text-slate-900">选择一个会话开始聊天</p>
            <p className="mt-1 max-w-sm text-sm text-slate-500">
              与 AI 同事私聊委派任务，或在绑定代码仓库的项目群聊里和团队一起协作。
            </p>
            <div className="mt-5 flex flex-wrap justify-center gap-2">
              <Link
                to="/bots"
                className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-white px-3.5 py-1.5 text-sm font-medium text-slate-700 transition hover:border-slate-300 hover:bg-slate-50"
              >
                <Icon name="bot" size={15} />
                逛逛 Bot 市场
              </Link>
              <Link
                to="/projects"
                className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-white px-3.5 py-1.5 text-sm font-medium text-slate-700 transition hover:border-slate-300 hover:bg-slate-50"
              >
                <Icon name="folder" size={15} />
                管理项目仓库
              </Link>
            </div>
            <p className="mt-5 text-xs text-slate-400">
              按 <kbd className="rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 font-mono text-[11px] text-slate-500">⌘K</kbd> 随时快速跳转会话或 Bot
            </p>
          </div>
        ) : (
          <ChatPane chatId={chatId} renderGroup={renderGroup} />
        )}
      </section>
    </div>
  );
}
