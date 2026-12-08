/**
 * @fileoverview Chats: conversation list plus the active conversation, with
 * streaming bot replies, tool activity, attachments and interrupts.
 */
import {createContext, memo, useCallback, useContext, useEffect, useImperativeHandle, useLayoutEffect, useMemo, useRef, useState} from 'react';
import type {ClipboardEvent, DragEvent, FormEvent, MutableRefObject, ReactNode} from 'react';
import {Link, useNavigate, useParams, useSearchParams} from 'react-router';
import {EditorContent, useEditor, useEditorState} from '@tiptap/react';
import type {Editor} from '@tiptap/react';
import type {Node as PMNode} from '@tiptap/pm/model';

import {useAuth} from '../auth';
import {copyText} from '../clipboard';
import {loadDraft, saveDraft} from '../drafts';
import {BypassButton, MessageCard} from '../components/Approvals';
import {BrandMark} from '../components/BrandMark';
import {createComposerExtensions, type ChatKeymapCallbacks} from '../components/composerExtensions';
import {docToMarkdown, markdownToEditorHtml} from '../components/composerMarkdown';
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

/** Builds a chat URL that opens directly on a specific message and highlights `keyword`. */
export function chatMessageUrl(chatId: number, messageId: number, keyword: string): string {
  const params = new URLSearchParams({jump: String(messageId)});
  if (keyword.trim()) params.set('q', keyword.trim());
  return `/chats/${chatId}?${params.toString()}`;
}

/**
 * Executes a pending `?jump=<id>&q=<keyword>` navigation once the chat's
 * message list has mounted, then strips the transient query parameters.
 */
export function usePendingJump(
  messagesReady: boolean,
  jumpRef: MutableRefObject<JumpToMessageFn | null>,
): void {
  const [searchParams, setSearchParams] = useSearchParams();
  const rawJump = searchParams.get('jump');
  const rawQuery = searchParams.get('q') ?? '';

  useEffect(() => {
    if (!messagesReady || !rawJump || !jumpRef.current) return;
    const id = Number(rawJump);
    const next = new URLSearchParams(searchParams);
    next.delete('jump');
    next.delete('q');
    setSearchParams(next, {replace: true});
    if (Number.isInteger(id) && id > 0) {
      void jumpRef.current(id, rawQuery || undefined);
    }
  }, [messagesReady, rawJump, rawQuery, searchParams, setSearchParams, jumpRef]);
}

/** Conversation list with unread counts; refreshes on realtime activity. */
function ChatList({
  activeId,
  extraActions,
  onGlobalSearch,
}: {
  activeId: number | null;
  extraActions?: ReactNode;
  onGlobalSearch?(): void;
}) {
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
          {onGlobalSearch && (
            <Button
              size="sm"
              variant="ghost"
              onClick={onGlobalSearch}
              aria-label="全局搜索聊天记录"
              title="跨会话搜索历史消息"
            >
              <Icon name="search" size={16} />
            </Button>
          )}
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
export const MessageItem = memo(function MessageItem({
  msg,
  mine,
  avatar,
  renderCard,
  onQuote,
  onSelect,
  onStopBot,
  onRecalled,
  recalledContent,
  onReedit,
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
  /** Called right after recalling this message so the session can offer re-editing. */
  onRecalled?(updated: ChatMessage, originalContent: string): void;
  /** Original text of a message this user just recalled in the current session. */
  recalledContent?: string;
  /** Inserts the recalled message's text back into the composer for editing. */
  onReedit?(content: string): void;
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
      <p
        id={`msg-${msg.id}`}
        className="flex flex-wrap items-center justify-center gap-2 py-2 text-center text-sm text-slate-500"
        data-testid="recalled"
      >
        <span>{mine ? '你' : msg.sender_name} 撤回了一条消息</span>
        {mine && recalledContent && onReedit && (
          <button
            type="button"
            onClick={() => onReedit(recalledContent)}
            className="cursor-pointer font-medium text-slate-700 underline decoration-slate-300 underline-offset-2 transition hover:text-slate-900 hover:decoration-slate-900"
          >
            重新编辑
          </button>
        )}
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
    const original = msg.content;
    try {
      const updated = await authed<ChatMessage>(`/api/chats/${msg.chat_id}/messages/${msg.id}/recall`, {method: 'POST'});
      onRecalled?.(updated, original);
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
          {msg.content ? (
            <>
              <Markdown streaming={!mine && streaming} inverted={mine} preserveBreaks={msg.bot_id === null}>
                {msg.content}
              </Markdown>
              {!mine && streaming && <span aria-hidden className="ml-0.5 inline-block h-4 w-1.5 animate-pulse rounded-sm bg-slate-400 align-text-bottom" />}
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
});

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

/** Imperative handle exposed by {@link Composer} for focus, recall re-edit and @-mention insertion. */
export interface ComposerHandle {
  focus(toEnd?: boolean): void;
  replaceBeforeCaret(deleteChars: number, insertText: string): void;
  appendMarkdown(markdown: string): void;
}

/** An active (running or queued) bot that can be stopped individually. */
export interface BusyBot {
  id: number;
  name: string;
  avatar_url?: string | null;
  queued?: boolean;
}

/** Extracts text in the current block immediately preceding a collapsed caret. */
function getTextBeforeCaret(editor: Editor): string {
  const {$from, empty} = editor.state.selection;
  if (!empty) return '';
  return $from.parent.textBetween(0, $from.parentOffset, '\n', '\0');
}

/** O(1) check for any non-whitespace character without serializing the full doc. */
function hasNonEmptyText(doc: PMNode): boolean {
  let found = false;
  doc.descendants((node) => {
    if (found) return false;
    if (node.isText && node.text && /\S/.test(node.text)) {
      found = true;
      return false;
    }
    return true;
  });
  return found;
}

/** Whether the editor contains multiple blocks, a code fence or a multi-item list. */
function isMultiBlockDoc(doc: PMNode): boolean {
  if (doc.childCount > 1) {
    let nonEmpty = 0;
    for (let i = 0; i < doc.childCount; i++) {
      const child = doc.child(i);
      if (child.type.name !== 'paragraph' || child.childCount > 0) {
        nonEmpty += 1;
        if (nonEmpty > 1) return true;
      }
    }
    return false;
  }
  const first = doc.firstChild;
  if (!first) return false;
  if (first.type.name === 'codeBlock') return true;
  return (first.type.name === 'bulletList' || first.type.name === 'orderedList') && first.childCount > 1;
}

interface FormatFlags {
  bold: boolean;
  italic: boolean;
  code: boolean;
  codeBlock: boolean;
  bulletList: boolean;
  orderedList: boolean;
  blockquote: boolean;
  link: boolean;
}

const EMPTY_FORMAT_FLAGS: FormatFlags = {
  bold: false,
  italic: false,
  code: false,
  codeBlock: false,
  bulletList: false,
  orderedList: false,
  blockquote: false,
  link: false,
};

function sameFormatFlags(a: FormatFlags, b: FormatFlags | null): boolean {
  return (
    b !== null &&
    a.bold === b.bold &&
    a.italic === b.italic &&
    a.code === b.code &&
    a.codeBlock === b.codeBlock &&
    a.bulletList === b.bulletList &&
    a.orderedList === b.orderedList &&
    a.blockquote === b.blockquote &&
    a.link === b.link
  );
}

const DRAFT_SAVE_DELAY_MS = 400;

/**
 * Formatting toolbar mounted only while expanded so collapsed mobile typing
 * never runs `editor.isActive(...)` checks or subscribes to ProseMirror transactions.
 */
const ComposerFormatToolbar = memo(function ComposerFormatToolbar({
  editor,
  uploading,
  onPickFiles,
  onClose,
  escapeLinkRef,
  stopControl,
  sendButton,
}: {
  editor: Editor | null;
  uploading: boolean;
  onPickFiles(): void;
  onClose(): void;
  escapeLinkRef: MutableRefObject<() => boolean>;
  stopControl: ReactNode;
  sendButton: ReactNode;
}) {
  const [linkOpen, setLinkOpen] = useState(false);
  const [linkUrl, setLinkUrl] = useState('');
  const linkWrapRef = useRef<HTMLDivElement>(null);
  const linkInputRef = useRef<HTMLInputElement>(null);

  const fmt =
    useEditorState({
      editor,
      equalityFn: sameFormatFlags,
      selector: ({editor: ed}): FormatFlags => {
        if (!ed) return EMPTY_FORMAT_FLAGS;
        return {
          bold: ed.isActive('bold'),
          italic: ed.isActive('italic'),
          code: ed.isActive('code'),
          codeBlock: ed.isActive('codeBlock'),
          bulletList: ed.isActive('bulletList'),
          orderedList: ed.isActive('orderedList'),
          blockquote: ed.isActive('blockquote'),
          link: ed.isActive('link'),
        };
      },
    }) ?? EMPTY_FORMAT_FLAGS;

  useEffect(() => {
    escapeLinkRef.current = () => {
      if (!linkOpen) return false;
      setLinkOpen(false);
      return true;
    };
    return () => {
      escapeLinkRef.current = () => false;
    };
  }, [linkOpen, escapeLinkRef]);

  useEffect(() => {
    if (!linkOpen) return;
    const onPointerDown = (e: MouseEvent) => {
      if (linkWrapRef.current && !linkWrapRef.current.contains(e.target as Node)) {
        setLinkOpen(false);
      }
    };
    const onKeyDown = (e: globalThis.KeyboardEvent) => {
      if (e.key === 'Escape') {
        setLinkOpen(false);
        editor?.commands.focus();
      }
    };
    document.addEventListener('mousedown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [linkOpen, editor]);

  const runCmd = (fn: (ed: Editor) => void) => {
    if (!editor || editor.isDestroyed) return;
    editor.view.dom.focus();
    fn(editor);
  };

  const openLinkPopover = () => {
    if (!editor) return;
    const current = String(editor.getAttributes('link').href ?? '');
    setLinkUrl(current || 'https://');
    setLinkOpen((v) => !v);
    requestAnimationFrame(() => {
      linkInputRef.current?.focus();
      linkInputRef.current?.select();
    });
  };

  const applyLink = (e: FormEvent) => {
    e.preventDefault();
    if (!editor) return;
    const raw = linkUrl.trim();
    if (!raw) {
      editor.chain().focus().extendMarkRange('link').unsetLink().run();
      setLinkOpen(false);
      return;
    }
    const href = /^https?:\/\/|^mailto:/i.test(raw) ? raw : `https://${raw}`;
    if (editor.state.selection.empty && !editor.isActive('link')) {
      editor
        .chain()
        .focus()
        .insertContent({type: 'text', text: href, marks: [{type: 'link', attrs: {href}}]})
        .run();
    } else {
      editor.chain().focus().extendMarkRange('link').setLink({href}).run();
    }
    setLinkOpen(false);
  };

  const removeLink = () => {
    editor?.chain().focus().extendMarkRange('link').unsetLink().run();
    setLinkOpen(false);
  };

  const fmtBtn = (active: boolean) =>
    `flex size-7 shrink-0 cursor-pointer items-center justify-center rounded-lg transition-colors ${
      active
        ? 'bg-slate-100 text-slate-900'
        : 'text-slate-500 hover:bg-slate-100 hover:text-slate-900'
    }`;

  return (
    <div className="mt-2 flex items-center gap-1 border-t border-slate-100 pt-2">
      <button
        type="button"
        aria-label="添加附件"
        title="添加附件"
        disabled={uploading}
        onClick={onPickFiles}
        className="flex size-7 shrink-0 cursor-pointer items-center justify-center rounded-lg text-slate-500 transition-colors hover:bg-slate-100 hover:text-slate-900 disabled:cursor-wait"
      >
        <Icon name="plus" size={16} />
      </button>
      <span aria-hidden className="h-3.5 w-px shrink-0 bg-slate-200 sm:mx-0.5" />
      <div role="toolbar" aria-label="Markdown 格式工具栏" className="flex min-w-0 items-center gap-0 sm:gap-0.5">
        <button
          type="button"
          aria-label="加粗"
          aria-pressed={fmt.bold}
          title="加粗（⌘B）"
          onMouseDown={(e) => e.preventDefault()}
          onClick={() => runCmd((ed) => ed.chain().focus().toggleBold().run())}
          className={fmtBtn(fmt.bold)}
        >
          <Icon name="bold" size={14} strokeWidth={2.2} />
        </button>
        <button
          type="button"
          aria-label="斜体"
          aria-pressed={fmt.italic}
          title="斜体（⌘I）"
          onMouseDown={(e) => e.preventDefault()}
          onClick={() => runCmd((ed) => ed.chain().focus().toggleItalic().run())}
          className={fmtBtn(fmt.italic)}
        >
          <Icon name="italic" size={14} />
        </button>
        <button
          type="button"
          aria-label="行内代码"
          aria-pressed={fmt.code}
          title="行内代码（⌘E）"
          onMouseDown={(e) => e.preventDefault()}
          onClick={() => runCmd((ed) => ed.chain().focus().toggleCode().run())}
          className={fmtBtn(fmt.code)}
        >
          <Icon name="code" size={15} />
        </button>
        <button
          type="button"
          aria-label="代码块"
          aria-pressed={fmt.codeBlock}
          title="代码块（输入 ``` 加空格或回车）"
          onMouseDown={(e) => e.preventDefault()}
          onClick={() => runCmd((ed) => ed.chain().focus().toggleCodeBlock().run())}
          className={fmtBtn(fmt.codeBlock)}
        >
          <Icon name="terminal" size={14} />
        </button>
        <button
          type="button"
          aria-label="无序列表"
          aria-pressed={fmt.bulletList}
          title="无序列表（行首输入 - 加空格）"
          onMouseDown={(e) => e.preventDefault()}
          onClick={() => runCmd((ed) => ed.chain().focus().toggleBulletList().run())}
          className={fmtBtn(fmt.bulletList)}
        >
          <Icon name="list" size={15} />
        </button>
        <button
          type="button"
          aria-label="有序列表"
          aria-pressed={fmt.orderedList}
          title="有序列表（行首输入 1. 加空格）"
          onMouseDown={(e) => e.preventDefault()}
          onClick={() => runCmd((ed) => ed.chain().focus().toggleOrderedList().run())}
          className={fmtBtn(fmt.orderedList)}
        >
          <Icon name="listOrdered" size={15} />
        </button>
        <button
          type="button"
          aria-label="引用块"
          aria-pressed={fmt.blockquote}
          title="引用块（行首输入 > 加空格）"
          onMouseDown={(e) => e.preventDefault()}
          onClick={() => runCmd((ed) => ed.chain().focus().toggleBlockquote().run())}
          className={fmtBtn(fmt.blockquote)}
        >
          <Icon name="textQuote" size={14} />
        </button>
        <div ref={linkWrapRef} className="relative">
          <button
            type="button"
            aria-label="插入链接"
            aria-pressed={fmt.link}
            aria-expanded={linkOpen}
            title="插入链接"
            onMouseDown={(e) => e.preventDefault()}
            onClick={openLinkPopover}
            className={fmtBtn(fmt.link || linkOpen)}
          >
            <Icon name="link" size={14} />
          </button>
          {linkOpen && (
            <form
              onSubmit={applyLink}
              className="absolute bottom-full left-0 z-20 mb-2 flex w-64 items-center gap-1 rounded-xl border border-slate-200 bg-white p-1.5 shadow-lg"
            >
              <input
                ref={linkInputRef}
                type="url"
                value={linkUrl}
                onChange={(e) => setLinkUrl(e.target.value)}
                placeholder="https://example.com"
                aria-label="链接地址"
                className="min-w-0 flex-1 rounded-lg border border-slate-200 bg-slate-50 px-2 py-1 text-xs text-slate-900 outline-none focus:border-slate-400"
              />
              <button
                type="submit"
                className="shrink-0 cursor-pointer rounded-lg bg-slate-900 px-2 py-1 text-xs font-medium text-white hover:bg-slate-700"
              >
                应用
              </button>
              {fmt.link && (
                <button
                  type="button"
                  onClick={removeLink}
                  aria-label="移除链接"
                  className="shrink-0 cursor-pointer rounded-lg px-1.5 py-1 text-xs text-slate-500 hover:bg-slate-100 hover:text-red-600"
                >
                  移除
                </button>
              )}
            </form>
          )}
        </div>
      </div>
      <div className="ml-auto flex shrink-0 items-center gap-1">
        <button
          type="button"
          aria-label="Markdown 格式"
          aria-pressed={true}
          title="收起格式栏"
          onMouseDown={(e) => e.preventDefault()}
          onClick={onClose}
          className="flex size-7 shrink-0 cursor-pointer items-center justify-center rounded-lg bg-slate-100 text-slate-900 transition-colors hover:bg-slate-200"
        >
          <span aria-hidden className="text-[12px] leading-none font-semibold tracking-tight">
            Aa
          </span>
        </button>
        {stopControl}
        {sendButton}
      </div>
    </div>
  );
});

/** WYSIWYG inline Markdown message input with attachments, Enter-to-send and per-bot stop. */
export const Composer = memo(function Composer({
  chatId,
  busy,
  busyBots,
  onSent,
  onStop,
  placeholder = '输入消息，支持 Markdown；Enter 发送，Shift+Enter 换行',
  mentions = [],
  composerRef,
  onBeforeCaretChange,
  interceptKeyDown,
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
  composerRef?: React.RefObject<ComposerHandle | null>;
  /** Fires whenever the text before the caret changes (used for @-mention matching). */
  onBeforeCaretChange?(beforeCaret: string): void;
  /** Optional keydown hook that runs before ProseMirror handles the key; return true to consume. */
  interceptKeyDown?(e: globalThis.KeyboardEvent): boolean;
  /** Message being quoted by the next send. */
  quote?: ChatMessage | null;
  onQuoteClear?(): void;
}) {
  const {authed, user} = useAuth();
  const [initial] = useState(() => loadDraft(user?.id, chatId));
  const [initialHtml] = useState(() => markdownToEditorHtml(initial.text));
  const [hasText, setHasText] = useState(() => Boolean(initial.text.trim()));
  const [multiBlock, setMultiBlock] = useState(false);
  const [files, setFiles] = useState<Pending[]>(initial.files);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [stopMenuOpen, setStopMenuOpen] = useState(false);
  const [mdOpen, setMdOpen] = useState(false);
  const [dragging, setDragging] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const stopWrapRef = useRef<HTMLDivElement>(null);
  const escapeLinkRef = useRef<() => boolean>(() => false);
  const multiBusy = (busyBots?.length ?? 0) > 1;
  const showStopMenu = stopMenuOpen && multiBusy;

  // Refs kept current on every render so stable Tiptap callbacks never close over stale state.
  const placeholderRef = useRef(placeholder);
  placeholderRef.current = placeholder;
  const onBeforeCaretRef = useRef(onBeforeCaretChange);
  onBeforeCaretRef.current = onBeforeCaretChange;
  const interceptKeyRef = useRef(interceptKeyDown);
  interceptKeyRef.current = interceptKeyDown;
  const userIdRef = useRef(user?.id);
  userIdRef.current = user?.id;
  const chatIdRef = useRef(chatId);
  chatIdRef.current = chatId;
  const filesRef = useRef(files);
  filesRef.current = files;
  const latestTextRef = useRef(initial.text);
  const draftDirtyRef = useRef(false);
  const draftTimerRef = useRef<number | undefined>(undefined);
  const lastBeforeCaretRef = useRef<string | null>(null);
  const editorRef = useRef<Editor | null>(null);

  const flushDraft = useCallback(() => {
    window.clearTimeout(draftTimerRef.current);
    draftTimerRef.current = undefined;
    const ed = editorRef.current;
    const text = ed && !ed.isDestroyed ? docToMarkdown(ed.state.doc) : latestTextRef.current;
    latestTextRef.current = text;
    draftDirtyRef.current = false;
    saveDraft(userIdRef.current, chatIdRef.current, {text, files: filesRef.current});
  }, []);

  const scheduleDraftSave = useCallback(() => {
    draftDirtyRef.current = true;
    window.clearTimeout(draftTimerRef.current);
    draftTimerRef.current = window.setTimeout(flushDraft, DRAFT_SAVE_DELAY_MS);
  }, [flushDraft]);

  const upload = async (list: FileList | File[] | null) => {
    if (!list?.length) return;
    setUploading(true);
    setError(null);
    try {
      for (const file of Array.from(list)) {
        const form = new FormData();
        form.append('file', file);
        const att = await authed<Pending>(`/api/chats/${chatId}/attachments`, {body: form});
        setFiles((fs) => {
          const next = [...fs, att];
          filesRef.current = next;
          return next;
        });
      }
      flushDraft();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setUploading(false);
      if (fileInput.current) fileInput.current.value = '';
    }
  };

  const sendRef = useRef<() => void>(() => {});
  const escapeRef = useRef<() => void>(() => {});
  const callbacksRef = useRef<ChatKeymapCallbacks>({
    onSend: () => sendRef.current(),
    onEscape: () => escapeRef.current(),
  });

  const extensions = useMemo(() => createComposerExtensions(placeholderRef, callbacksRef), []);
  // Keep editorProps referentially stable so @tiptap/react never calls
  // editor.setOptions / view.setProps / view.updateState on re-renders (which stalls mobile IME).
  const editorProps = useMemo(
    () => ({
      attributes: {
        role: 'textbox',
        'aria-label': '消息',
        'aria-multiline': 'true',
      },
      handleKeyDown: (_view: unknown, event: globalThis.KeyboardEvent) => {
        if (event.isComposing) return false;
        if (interceptKeyRef.current?.(event)) return true;
        return false;
      },
    }),
    [],
  );

  const notifyBeforeCaret = useCallback((ed: Editor) => {
    const cb = onBeforeCaretRef.current;
    if (!cb) return;
    const before = getTextBeforeCaret(ed);
    if (before === lastBeforeCaretRef.current) return;
    lastBeforeCaretRef.current = before;
    cb(before);
  }, []);

  const editor = useEditor({
    extensions,
    content: initialHtml,
    editorProps,
    onCreate: ({editor: ed}) => {
      editorRef.current = ed;
      setHasText(hasNonEmptyText(ed.state.doc));
      setMultiBlock(isMultiBlockDoc(ed.state.doc));
    },
    onUpdate: ({editor: ed}) => {
      setHasText(hasNonEmptyText(ed.state.doc));
      setMultiBlock(isMultiBlockDoc(ed.state.doc));
      scheduleDraftSave();
      notifyBeforeCaret(ed);
    },
    onSelectionUpdate: ({editor: ed}) => {
      notifyBeforeCaret(ed);
    },
  });
  editorRef.current = editor;

  useImperativeHandle(
    composerRef,
    () => ({
      focus(toEnd = false) {
        if (!editor || editor.isDestroyed) return;
        editor.view.dom.focus();
        editor.commands.focus(toEnd ? 'end' : undefined);
      },
      replaceBeforeCaret(deleteChars: number, insertText: string) {
        if (!editor || editor.isDestroyed) return;
        const {$from} = editor.state.selection;
        const from = Math.max($from.start(), $from.pos - deleteChars);
        editor.chain().focus().deleteRange({from, to: $from.pos}).insertContent(insertText).run();
      },
      appendMarkdown(markdown: string) {
        if (!editor || editor.isDestroyed) return;
        const cur = docToMarkdown(editor.state.doc);
        const next = cur.trim() ? `${cur}\n${markdown}` : markdown;
        editor.commands.setContent(markdownToEditorHtml(next), {emitUpdate: true});
        editor.commands.focus('end');
      },
    }),
    [editor],
  );

  // Flush unsent drafts on unmount or tab backgrounding instead of writing localStorage on every keystroke.
  useEffect(() => {
    const flushIfDirty = () => {
      if (draftDirtyRef.current) flushDraft();
    };
    const onVisibility = () => {
      if (document.visibilityState === 'hidden') flushIfDirty();
    };
    window.addEventListener('pagehide', flushIfDirty);
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      window.removeEventListener('pagehide', flushIfDirty);
      document.removeEventListener('visibilitychange', onVisibility);
      flushIfDirty();
    };
  }, [flushDraft]);

  // Picking a message to quote moves the cursor to the input.
  useEffect(() => {
    if (quote && editor && !editor.isDestroyed) {
      editor.view.dom.focus();
      editor.commands.focus();
    }
  }, [quote, editor]);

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

  const send = async () => {
    if (editor && !editor.isDestroyed) {
      (editor.view as unknown as {domObserver?: {flush(): void}}).domObserver?.flush();
    }
    const content = editor && !editor.isDestroyed ? docToMarkdown(editor.state.doc) : latestTextRef.current;
    if ((!content.trim() && files.length === 0) || uploading) return;
    setError(null);
    try {
      const msg = await authed<ChatMessage>(`/api/chats/${chatId}/messages`, {
        body: {content, attachment_ids: files.map((f) => f.id), mentions, ...(quote ? {quote_id: quote.id} : {})},
      });
      if (editor && !editor.isDestroyed) editor.commands.clearContent(false);
      window.clearTimeout(draftTimerRef.current);
      draftTimerRef.current = undefined;
      draftDirtyRef.current = false;
      latestTextRef.current = '';
      filesRef.current = [];
      lastBeforeCaretRef.current = '';
      saveDraft(user?.id, chatId, {text: '', files: []});
      setHasText(false);
      setMultiBlock(false);
      setFiles([]);
      escapeLinkRef.current();
      onBeforeCaretRef.current?.('');
      onQuoteClear?.();
      onSent(msg);
    } catch (e) {
      setError((e as Error).message);
    }
  };
  sendRef.current = () => {
    void send();
  };
  escapeRef.current = () => {
    if (escapeLinkRef.current()) return;
    if (quote) onQuoteClear?.();
  };

  // Pasted screenshots and files copied in the file manager become attachments.
  // Clipboards from Word, Excel or a web page carry a picture next to HTML; those paste as text.
  const onPasteCapture = (e: ClipboardEvent<HTMLDivElement>) => {
    const data = e.clipboardData;
    if (!data) return;
    const pasted = Array.from(data.files);
    if (!pasted.length || data.types.includes('text/html')) return;
    e.preventDefault();
    e.stopPropagation();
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

  const cardMode = mdOpen || Boolean(quote) || files.length > 0 || multiBlock;
  const toggleMd = useCallback(() => {
    setMdOpen((v) => !v);
    requestAnimationFrame(() => {
      const ed = editorRef.current;
      if (ed && !ed.isDestroyed) ed.commands.focus();
    });
  }, []);
  const pickFiles = useCallback(() => {
    fileInput.current?.click();
  }, []);

  const stopControl = busy && (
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
        className={`relative flex shrink-0 cursor-pointer items-center justify-center rounded-full border transition-colors ${
          mdOpen ? 'size-8' : 'size-9'
        } ${
          showStopMenu
            ? 'border-slate-400 bg-slate-100 text-slate-900'
            : 'border-slate-300 text-slate-700 hover:bg-slate-100'
        }`}
      >
        <Icon name="stop" size={mdOpen ? 14 : 16} />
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
  );

  const sendButton = (
    <button
      type="button"
      aria-label="发送"
      onClick={send}
      disabled={(!hasText && files.length === 0) || uploading}
      className={`flex shrink-0 cursor-pointer items-center justify-center rounded-full bg-slate-900 text-white transition-colors hover:bg-slate-700 disabled:cursor-not-allowed disabled:bg-slate-100 disabled:text-slate-400 ${
        mdOpen ? 'size-8' : 'size-9'
      }`}
    >
      <Icon name="send" size={mdOpen ? 15 : 16} />
    </button>
  );

  return (
    <div className="px-3 pt-2 pb-[max(0.75rem,env(safe-area-inset-bottom))]">
      <div
        data-testid="composer"
        onDragOver={onDragOver}
        onDragLeave={onDragLeave}
        onDrop={onDrop}
        className={`mx-auto max-w-3xl border bg-white transition-[border-radius,border-color,box-shadow] duration-150 ${
          cardMode ? 'rounded-2xl px-2.5 pt-2.5 pb-2 sm:px-3' : 'rounded-[28px] px-2 py-1.5'
        } ${
          dragging
            ? 'border-indigo-400 ring-2 ring-indigo-100'
            : 'border-slate-200 shadow-[0_1px_2px_rgba(15,23,42,0.04)] focus-within:border-slate-300 focus-within:shadow-[0_4px_16px_rgba(15,23,42,0.06)]'
        }`}
      >
        <input ref={fileInput} type="file" multiple hidden onChange={(e) => upload(e.target.files)} />
        {dragging && <p className="mb-1.5 px-1 text-xs text-indigo-700">松开即可添加附件</p>}
        {uploading && <p role="status" className="mb-1.5 px-1 text-xs text-slate-500">正在上传附件…</p>}
        {error && (
          <p role="alert" className="mb-1.5 px-1 text-xs text-red-700">
            {error}
          </p>
        )}
        {quote && (
          <div className="mb-2 flex items-start gap-2 rounded-xl bg-slate-100 py-1.5 pr-1.5 pl-3 text-xs text-slate-600">
            <Icon name="quote" size={13} className="mt-0.5 shrink-0 text-slate-500" />
            <p className="line-clamp-2 min-w-0 flex-1 break-words">
              <span className="font-medium text-slate-700">引用 {quote.sender_name}：</span>
              {excerpt(quote)}
            </p>
            <button
              type="button"
              aria-label="取消引用"
              onClick={onQuoteClear}
              className="cursor-pointer rounded-md p-0.5 text-slate-500 hover:bg-slate-200 hover:text-slate-800"
            >
              <Icon name="close" size={12} />
            </button>
          </div>
        )}
        {files.length > 0 && (
          <ul className="mb-2 flex flex-wrap gap-1.5">
            {files.map((f) => (
              <li
                key={f.id}
                className="inline-flex items-center gap-1 rounded-lg bg-slate-100 py-1 pr-1.5 pl-2.5 text-xs text-slate-700"
              >
                {f.filename}
                <button
                  type="button"
                  aria-label={`移除 ${f.filename}`}
                  onClick={() => {
                    setFiles((fs) => {
                      const next = fs.filter((x) => x.id !== f.id);
                      filesRef.current = next;
                      return next;
                    });
                    flushDraft();
                  }}
                  className="cursor-pointer rounded p-0.5 hover:bg-slate-200"
                >
                  <Icon name="close" size={12} />
                </button>
              </li>
            ))}
          </ul>
        )}
        <div className={mdOpen ? 'flex flex-col' : 'flex items-end gap-1.5'}>
          {!mdOpen && (
            <button
              type="button"
              aria-label="添加附件"
              title="添加附件"
              disabled={uploading}
              onClick={() => fileInput.current?.click()}
              className="flex size-9 shrink-0 cursor-pointer items-center justify-center rounded-full text-slate-500 transition-colors hover:bg-slate-100 hover:text-slate-900 disabled:cursor-wait"
            >
              <Icon name="plus" size={18} />
            </button>
          )}
          <div
            onPasteCapture={onPasteCapture}
            onClick={(e) => {
              if (e.target === e.currentTarget && editor && !editor.isDestroyed) editor.commands.focus('end');
            }}
            className={`composer-pm max-h-[260px] overflow-y-auto text-base text-slate-900 sm:text-[15px] ${
              mdOpen ? 'min-h-[60px] w-full px-0.5 py-0.5' : 'min-h-[36px] min-w-0 flex-1 px-1 py-1.5'
            }`}
          >
            <EditorContent editor={editor} />
          </div>
          {mdOpen ? (
            <ComposerFormatToolbar
              editor={editor}
              uploading={uploading}
              onPickFiles={pickFiles}
              onClose={toggleMd}
              escapeLinkRef={escapeLinkRef}
              stopControl={stopControl}
              sendButton={sendButton}
            />
          ) : (
            <div className="flex shrink-0 items-center gap-1">
              <button
                type="button"
                aria-label="Markdown 格式"
                aria-pressed={false}
                title="展开格式栏"
                onMouseDown={(e) => e.preventDefault()}
                onClick={toggleMd}
                className="flex size-9 shrink-0 cursor-pointer items-center justify-center rounded-full text-slate-500 transition-colors hover:bg-slate-100 hover:text-slate-900"
              >
                <span aria-hidden className="text-[13px] leading-none font-semibold tracking-tight">
                  Aa
                </span>
              </button>
              {stopControl}
              {sendButton}
            </div>
          )}
        </div>
      </div>
    </div>
  );
});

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

  const messagesRef = useRef(messages);
  messagesRef.current = messages;

  const loadOlder = useCallback(async () => {
    const cur = messagesRef.current;
    if (!cur?.length) return;
    const rows = await authed<ChatMessage[]>(`/api/chats/${chatId}/messages?limit=50&before=${cur[0].id}`);
    setHasMore(rows.length === 50);
    setMessages((ms) => [...rows, ...(ms ?? [])]);
  }, [authed, chatId]);

  /**
   * Loads older pages until message `id` is in the list.
   * @return Whether the message exists in this chat.
   */
  const loadThrough = useCallback(
    async (id: number): Promise<boolean> => {
      const cur = messagesRef.current;
      if (!cur?.length) return false;
      if (cur.some((m) => m.id === id)) return true;
      if (cur[0].id < id) return false;
      const pages: ChatMessage[][] = [];
      let before = cur[0].id;
      let more = true;
      while (more && before > id) {
        const page = await authed<ChatMessage[]>(`/api/chats/${chatId}/messages?limit=200&before=${before}`);
        if (!page.length) {
          more = false;
          break;
        }
        pages.unshift(page);
        more = page.length === 200;
        before = page[0].id;
      }
      const rows = pages.flat();
      if (rows.length) {
        setHasMore(more);
        setMessages((ms) => {
          const list = ms ?? [];
          const seen = new Set(list.map((m) => m.id));
          return [...rows.filter((m) => !seen.has(m.id)), ...list];
        });
      }
      return rows.some((m) => m.id === id);
    },
    [authed, chatId],
  );

  return {messages, busy, queued, hasMore, error, upsert, loadOlder, loadThrough, connected};
}

/** Finds the bounding rect of the first case-insensitive match of `keyword` (or its tokens) inside `root`. */
function findKeywordRect(root: HTMLElement, keyword: string): DOMRect | null {
  const cleaned = keyword.replace(/[\u2006\u200b]+/g, ' ').trim().toLowerCase();
  if (!cleaned || typeof document.createTreeWalker !== 'function') return null;
  const tokens = cleaned.split(/\s+/).filter(Boolean);
  const candidates = tokens.length > 1 ? [cleaned, ...[...tokens].sort((a, b) => b.length - a.length)] : [cleaned];
  for (const needle of candidates) {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let node: Node | null = walker.nextNode();
    while (node) {
      const val = node.nodeValue;
      if (val) {
        const idx = val.toLowerCase().indexOf(needle);
        if (idx >= 0) {
          const range = document.createRange();
          if (typeof range.getBoundingClientRect !== 'function') return null;
          range.setStart(node, idx);
          range.setEnd(node, idx + needle.length);
          const rect = range.getBoundingClientRect();
          if (rect.height > 0 || rect.width > 0) return rect;
        }
      }
      node = walker.nextNode();
    }
  }
  return null;
}

/** Computes and applies the exact scrollTop inside `container` for target message `el`. */
function scrollMessageIntoView(
  container: HTMLElement,
  el: HTMLElement,
  keyword: string | undefined,
  allowSmooth: boolean,
): void {
  const cRect = container.getBoundingClientRect();
  const eRect = el.getBoundingClientRect();
  if (cRect.height <= 0 || eRect.height <= 0) {
    el.scrollIntoView?.({behavior: allowSmooth ? 'smooth' : 'auto', block: 'center'});
    return;
  }
  const kwRect = keyword ? findKeywordRect(el, keyword) : null;
  let desiredTop: number;
  if (kwRect) {
    const kwOffset = kwRect.top - cRect.top + container.scrollTop;
    desiredTop = kwOffset - cRect.height / 2 + kwRect.height / 2;
  } else {
    const elOffset = eRect.top - cRect.top + container.scrollTop;
    // Tall messages (e.g. long Markdown replies) align near the top instead of burying their start.
    desiredTop =
      eRect.height > cRect.height * 0.65
        ? elOffset - 24
        : elOffset - (cRect.height - eRect.height) / 2;
  }
  const maxTop = Math.max(0, container.scrollHeight - cRect.height);
  const targetTop = Math.max(0, Math.min(desiredTop, maxTop));
  const far = Math.abs(targetTop - container.scrollTop) > cRect.height * 1.5;
  const behavior: ScrollBehavior = allowSmooth && !far ? 'smooth' : 'auto';
  if (typeof container.scrollTo === 'function') {
    container.scrollTo({top: targetTop, behavior});
  } else {
    container.scrollTop = targetTop;
  }
}

/** Jump function signature exposed via `jumpRef`. */
export type JumpToMessageFn = (id: number, keyword?: string) => Promise<boolean>;

/** Scrollable message list that sticks to the bottom while the user is there. */
export const MessageList = memo(function MessageList({
  chatId,
  messages,
  hasMore,
  onLoadOlder,
  avatars,
  renderCard,
  onQuote,
  onStopBot,
  onRecalled,
  recalledTexts,
  onReedit,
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
  /** Called when a user recalls a message so the caller can remember its text for re-editing. */
  onRecalled?(updated: ChatMessage, originalContent: string): void;
  /** Session-only map of `{messageId: originalText}` for messages this user recalled. */
  recalledTexts?: Record<number, string>;
  /** Restores a recalled message's original text into the composer. */
  onReedit?(content: string): void;
  /** Loads older messages until the given one is present; see `useChatStream`. */
  onLoadThrough?(id: number): Promise<boolean>;
  /** Shows bot avatars and names next to replies; see `MessageItem`. */
  showSender?: boolean;
  /** Receives the list's jump function, so the header search can use it. */
  jumpRef?: MutableRefObject<JumpToMessageFn | null>;
}) {
  const {user} = useAuth();
  const box = useRef<HTMLDivElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  const jumpLockRef = useRef(false);
  const cancelStabilizeRef = useRef<(() => void) | null>(null);
  const flashTimerRef = useRef<number | undefined>(undefined);
  const [atBottom, setAtBottom] = useState(true);
  const last = messages[messages.length - 1];
  const [selected, setSelected] = useState<number[] | null>(null);
  const [sharing, setSharing] = useState(false);
  const selecting = selected !== null;

  useEffect(() => {
    setSelected(null);
    cancelStabilizeRef.current?.();
    cancelStabilizeRef.current = null;
  }, [chatId]);
  useEffect(
    () => () => {
      cancelStabilizeRef.current?.();
      window.clearTimeout(flashTimerRef.current);
    },
    [],
  );
  useEffect(() => {
    if (!selecting) return;
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === 'Escape' && !sharing) setSelected(null);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [selecting, sharing]);

  const toggle = useCallback(
    (msg: ChatMessage) =>
      setSelected((cur) => {
        if (cur === null) return [msg.id];
        if (cur.includes(msg.id)) return cur.filter((id) => id !== msg.id);
        return cur.length >= MAX_SHARE ? cur : [...cur, msg.id];
      }),
    [],
  );

  useLayoutEffect(() => {
    const el = box.current;
    if (el && stick.current && !jumpLockRef.current) el.scrollTop = el.scrollHeight;
  }, [messages.length, last?.content, last?.status]);

  const jumpTo = async (id: number, keyword?: string): Promise<boolean> => {
    cancelStabilizeRef.current?.();
    cancelStabilizeRef.current = null;
    // Leaving the bottom keeps newly loaded pages or incoming deltas from snapping back down.
    stick.current = false;
    jumpLockRef.current = true;
    const existed = Boolean(document.getElementById(`msg-${id}`));
    if (!existed && !(await onLoadThrough?.(id))) {
      jumpLockRef.current = false;
      return false;
    }
    // Wait until React commits the loaded page (and one extra frame for layout/images).
    let el: HTMLElement | null = null;
    for (let i = 0; i < 24; i++) {
      el = document.getElementById(`msg-${id}`);
      if (el) break;
      await new Promise((r) => requestAnimationFrame(r));
    }
    if (!el || !box.current) {
      jumpLockRef.current = false;
      return false;
    }
    const container = box.current;
    const targetEl = el;
    scrollMessageIntoView(container, targetEl, keyword, existed);

    // Re-trigger the flash animation cleanly even when jumping to the same message twice.
    targetEl.classList.remove('quote-flash');
    void targetEl.offsetWidth;
    targetEl.classList.add('quote-flash');
    window.clearTimeout(flashTimerRef.current);
    flashTimerRef.current = window.setTimeout(() => targetEl.classList.remove('quote-flash'), 2200);

    // Hold scroll position steady while async images / lazy charts above finish laying out.
    const cleanupFns: Array<() => void> = [];
    const finish = () => {
      jumpLockRef.current = false;
      while (cleanupFns.length) cleanupFns.pop()?.();
      if (cancelStabilizeRef.current === finish) cancelStabilizeRef.current = null;
    };
    cancelStabilizeRef.current = finish;

    const realign = () => {
      if (!jumpLockRef.current) return;
      const fresh = document.getElementById(`msg-${id}`);
      if (fresh && box.current) scrollMessageIntoView(box.current, fresh, keyword, false);
    };

    const rafId = requestAnimationFrame(realign);
    cleanupFns.push(() => cancelAnimationFrame(rafId));

    if (typeof ResizeObserver !== 'undefined' && contentRef.current) {
      const ro = new ResizeObserver(realign);
      ro.observe(contentRef.current);
      cleanupFns.push(() => ro.disconnect());
    }

    const onUserScroll = () => finish();
    container.addEventListener('wheel', onUserScroll, {passive: true});
    container.addEventListener('touchstart', onUserScroll, {passive: true});
    container.addEventListener('pointerdown', onUserScroll, {passive: true});
    cleanupFns.push(() => {
      container.removeEventListener('wheel', onUserScroll);
      container.removeEventListener('touchstart', onUserScroll);
      container.removeEventListener('pointerdown', onUserScroll);
    });

    const settleTimer = window.setTimeout(finish, 1000);
    cleanupFns.push(() => window.clearTimeout(settleTimer));
    return true;
  };
  const jumpToRef = useRef(jumpTo);
  jumpToRef.current = jumpTo;
  const jumpToId = useCallback((id: number) => jumpToRef.current(id), []);

  useEffect(() => {
    if (!jumpRef) return;
    jumpRef.current = (id, keyword) => jumpToRef.current(id, keyword);
    return () => {
      jumpRef.current = null;
    };
  }, [jumpRef]);

  const scrollToBottom = () => {
    cancelStabilizeRef.current?.();
    const el = box.current;
    if (!el) return;
    stick.current = true;
    setAtBottom(true);
    el.scrollTo?.({top: el.scrollHeight, behavior: 'smooth'}) ?? (el.scrollTop = el.scrollHeight);
  };

  return (
    <JumpToMessage.Provider value={jumpToId}>
    <div className="relative flex min-h-0 flex-1 flex-col">
    <div
      ref={box}
      onScroll={(e) => {
        const el = e.currentTarget;
        const near = el.scrollHeight - el.scrollTop - el.clientHeight < 120;
        if (!jumpLockRef.current) stick.current = near;
        setAtBottom(near);
      }}
      className="min-h-0 flex-1 overflow-y-auto bg-white px-3 py-4 sm:px-6"
    >
      <div ref={contentRef}>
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
          onRecalled={onRecalled}
          recalledContent={recalledTexts?.[m.id]}
          onReedit={onReedit}
          selecting={selecting}
          selected={selected?.includes(m.id) ?? false}
          showSender={showSender}
        />
      ))}
      </div>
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
});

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
  const [recalledTexts, setRecalledTexts] = useState<Record<number, string>>({});
  const composerRef = useRef<ComposerHandle>(null);
  const jumpRef = useRef<JumpToMessageFn | null>(null);
  const searchQueryRef = useRef('');
  usePendingJump(Boolean(stream.messages), jumpRef);

  const handleRecalled = useCallback(
    (updated: ChatMessage, originalContent: string) => {
      stream.upsert(updated);
      if (originalContent.trim()) {
        setRecalledTexts((prev) => ({...prev, [updated.id]: originalContent}));
      }
    },
    [stream.upsert],
  );
  const handleReedit = useCallback((content: string) => {
    composerRef.current?.appendMarkdown(content);
  }, []);
  const stopDm = useCallback(() => {
    void authed(`/api/chats/${chat.id}/interrupt`, {body: {}}).catch(() => undefined);
  }, [authed, chat.id]);
  const clearQuote = useCallback(() => setQuote(null), []);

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
          onRecalled={handleRecalled}
          recalledTexts={recalledTexts}
          onReedit={handleReedit}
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
          onHighlight={(q) => {
            searchQueryRef.current = q;
          }}
          jump={(id) => jumpRef.current?.(id, searchQueryRef.current) ?? Promise.resolve(false)}
          onOpenChatMessage={(cid, mid, kw) => navigate(chatMessageUrl(cid, mid, kw))}
          onClose={() => setSearching(false)}
        />
      )}
      <Composer
        chatId={chat.id}
        busy={stream.busy.length > 0}
        onSent={stream.upsert}
        onStop={stopDm}
        quote={quote}
        onQuoteClear={clearQuote}
        composerRef={composerRef}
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
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const [globalSearch, setGlobalSearch] = useState<{open: boolean; query: string}>({open: false, query: ''});

  useEffect(() => {
    if (searchParams.get('globalSearch') !== '1') return;
    const initialQ = searchParams.get('q') ?? '';
    const next = new URLSearchParams(searchParams);
    next.delete('globalSearch');
    next.delete('q');
    setSearchParams(next, {replace: true});
    setGlobalSearch({open: true, query: initialQ});
  }, [searchParams, setSearchParams]);

  return (
    <div className="flex h-full">
      <section
        className={`w-full shrink-0 border-r border-slate-200 bg-slate-50 md:w-72 lg:w-80 ${chatId !== null ? 'hidden md:block' : ''}`}
      >
        <ChatList
          activeId={chatId}
          extraActions={listActions}
          onGlobalSearch={() => setGlobalSearch({open: true, query: ''})}
        />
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
      {globalSearch.open && (
        <MessageSearch
          key={globalSearch.query}
          chatId={null}
          initialScope="all"
          initialQuery={globalSearch.query}
          onOpenChatMessage={(cid, mid, kw) => navigate(chatMessageUrl(cid, mid, kw))}
          onClose={() => setGlobalSearch({open: false, query: ''})}
        />
      )}
    </div>
  );
}
