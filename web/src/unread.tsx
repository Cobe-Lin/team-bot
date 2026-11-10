/**
 * @fileoverview The signed-in user's chat list, kept fresh from realtime
 * events so every screen can show unread badges and running bots.
 */
import {createContext, useContext, useEffect, useMemo, useRef} from 'react';
import type {ReactNode} from 'react';
import {useLocation} from 'react-router';

import {useApi, type Resource} from './hooks';
import {useRealtime} from './realtime';
import type {Chat} from './types';

interface ChatsState {
  chats: Resource<Chat[]>;
  /** Unread messages outside the chat on screen. */
  unread: number;
}

const ChatsContext = createContext<ChatsState | null>(null);

/** Events after which the list (unread, preview, order, busy) may change. */
function affectsList(e: {type: string; message?: unknown}): boolean {
  if (e.type === 'message.updated') return (e.message as {status?: string} | undefined)?.status !== 'streaming';
  return ['message.created', 'chat.updated', 'chat.removed', 'bot.status'].includes(e.type);
}

/** Id of the chat open in the current route, if any. */
function openChatId(pathname: string): number | null {
  const m = /^\/chats\/(\d+)/.exec(pathname);
  return m ? Number(m[1]) : null;
}

/**
 * Calls `reload` when the socket comes back after dropping, since events
 * sent while it was down are lost.
 */
export function useResync(connected: boolean, reload: () => void) {
  const seen = useRef(false);
  const dropped = useRef(false);
  useEffect(() => {
    if (connected) {
      if (dropped.current) reload();
      seen.current = true;
      dropped.current = false;
    } else if (seen.current) {
      dropped.current = true;
    }
  }, [connected, reload]);
}

/** Loads the chat list once for the whole signed-in layout. */
export function ChatsProvider({children}: {children: ReactNode}) {
  const chats = useApi<Chat[]>('/api/chats');
  const {reload} = chats;
  const {pathname} = useLocation();
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const connected = useRealtime((e) => {
    if (!affectsList(e)) return;
    clearTimeout(timer.current);
    timer.current = setTimeout(reload, 250);
  });
  useResync(connected, reload);
  useEffect(() => () => clearTimeout(timer.current), []);

  const active = openChatId(pathname);
  const unread = (chats.data ?? []).reduce((n, c) => (c.id === active ? n : n + c.unread), 0);

  useEffect(() => {
    const base = document.title.replace(/^\(\d+\+?\) /, '');
    document.title = unread > 0 ? `(${unread > 99 ? '99+' : unread}) ${base}` : base;
  }, [unread]);

  const value = useMemo(() => ({chats, unread}), [chats, unread]);
  return <ChatsContext.Provider value={value}>{children}</ChatsContext.Provider>;
}

/** The shared chat list, or `null` outside {@link ChatsProvider}. */
export function useChats(): ChatsState | null {
  return useContext(ChatsContext);
}

/** Red count badge; renders nothing for zero. */
export function UnreadBadge({count, className = ''}: {count: number; className?: string}) {
  if (count <= 0) return null;
  return (
    <span
      aria-label={`${count} 条未读`}
      className={`inline-flex min-w-[18px] shrink-0 items-center justify-center rounded-full bg-red-600 px-1.5 text-[11px] font-semibold leading-[18px] text-white ${className}`}
    >
      {count > 99 ? '99+' : count}
    </span>
  );
}
