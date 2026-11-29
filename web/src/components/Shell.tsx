/**
 * @fileoverview Signed-in layout: sidebar navigation on wide screens, a top
 * bar with a slide-in drawer on phones.
 */
import {useEffect, useState} from 'react';
import {Link, NavLink, Outlet, useLocation} from 'react-router';

import {useAuth} from '../auth';
import {currentSubscription, disablePush, enablePush, pushSupported} from '../push';
import {RealtimeProvider} from '../realtime';
import {ChatsProvider, UnreadBadge, useChats} from '../unread';
import {BrandMark} from './BrandMark';
import {Icon, type IconName} from './icons';

/** Navigation entries; `admin` ones are hidden from regular users. */
export const NAV: {to: string; label: string; icon: IconName; admin?: boolean}[] = [
  {to: '/chats', label: '聊天', icon: 'chat'},
  {to: '/calendar', label: '日历', icon: 'calendar'},
  {to: '/projects', label: '项目', icon: 'folder'},
  {to: '/bots', label: 'Bot 市场', icon: 'bot'},
  {to: '/skills', label: 'Skill 与插件', icon: 'blocks'},
  {to: '/env', label: '环境变量', icon: 'key'},
  {to: '/models', label: '模型配置', icon: 'cpu'},
  {to: '/admin/users', label: '用户管理', icon: 'users', admin: true},
  {to: '/admin/settings', label: '系统设置', icon: 'settings', admin: true},
  {to: '/admin/audit', label: '审计日志', icon: 'shield', admin: true},
];

function NavItems({onNavigate}: {onNavigate?(): void}) {
  const {user} = useAuth();
  const unread = useChats()?.unread ?? 0;
  return (
    <ul className="space-y-0.5">
      {NAV.filter((n) => !n.admin || user?.is_admin).map((n) => (
        <li key={n.to}>
          <NavLink
            to={n.to}
            onClick={onNavigate}
            className={({isActive}) =>
              `flex cursor-pointer items-center gap-2.5 rounded-xl px-3 py-2 text-[15px] transition-colors ${
                isActive ? 'bg-slate-200/70 font-medium text-slate-900' : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
              }`
            }
          >
            <Icon name={n.icon} />
            <span className="flex-1">{n.label}</span>
            {n.to === '/chats' && <UnreadBadge count={unread} />}
          </NavLink>
        </li>
      ))}
    </ul>
  );
}

/** Bell button that turns browser notifications on or off for this device. */
export function PushToggle() {
  const {authed} = useAuth();
  const [on, setOn] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!pushSupported()) return;
    currentSubscription().then(
      (sub) => setOn(sub !== null),
      () => setOn(false),
    );
  }, []);

  if (!pushSupported()) return null;

  const toggle = async () => {
    setBusy(true);
    setError(null);
    try {
      if (on) {
        await disablePush(authed);
        setOn(false);
      } else {
        await enablePush(authed);
        setOn(true);
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const label = on ? '关闭通知' : '开启通知';
  return (
    <button
      type="button"
      onClick={toggle}
      disabled={busy || on === null}
      aria-pressed={on ?? false}
      aria-label={label}
      title={error ?? (on ? '已开启审批与 @ 提醒，点击关闭' : '开启审批与 @ 提醒')}
      className={`shrink-0 cursor-pointer rounded-md p-1.5 hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-50 ${
        error ? 'text-red-700' : on ? 'text-indigo-700' : 'text-slate-600'
      }`}
    >
      <Icon name="bell" size={18} />
    </button>
  );
}

/** Up to two initials for the user's avatar: first letters of two Latin words, else the first character. */
function initials(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean);
  if (words.length >= 2 && /^[A-Za-z]/.test(words[0]) && /^[A-Za-z]/.test(words[1])) {
    return (words[0][0] + words[1][0]).toUpperCase();
  }
  return (words[0]?.[0] ?? '?').toUpperCase();
}

function UserBox() {
  const {user, logout} = useAuth();
  return (
    <div className="flex items-center justify-between gap-2 px-3 py-3">
      <span
        aria-hidden
        className="flex size-9 shrink-0 items-center justify-center rounded-full bg-slate-200 text-xs font-medium text-slate-700"
      >
        {initials(user?.display_name || user?.email || '')}
      </span>
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm font-medium">{user?.display_name}</p>
        <p className="truncate text-xs text-slate-500">{user?.email}</p>
      </div>
      <PushToggle />
      <button onClick={logout} className="shrink-0 cursor-pointer rounded-md px-2 py-1 text-sm text-slate-500 hover:bg-slate-100 hover:text-slate-900">
        退出
      </button>
    </div>
  );
}

/** Home link: brand mark plus wordmark. */
export function Logo({className = ''}: {className?: string}) {
  return (
    <Link to="/chats" className={`inline-flex cursor-pointer items-center gap-2 rounded-md text-base font-semibold tracking-tight text-slate-900 ${className}`}>
      <BrandMark size={24} />
      Team Bot
    </Link>
  );
}

/** Layout wrapper for authenticated routes. */
export function Shell() {
  return (
    <RealtimeProvider>
      <ChatsProvider>
        <Layout />
      </ChatsProvider>
    </RealtimeProvider>
  );
}

function Layout() {
  const [open, setOpen] = useState(false);
  const unread = useChats()?.unread ?? 0;
  const location = useLocation();
  const fullBleed = location.pathname.startsWith('/chats');
  return (
    <div className="flex h-dvh overflow-hidden">
      <aside className="hidden w-56 shrink-0 flex-col border-r border-slate-200 bg-slate-50 lg:flex">
        <p className="px-4 py-4"><Logo /></p>
        <nav className="flex-1 overflow-y-auto px-2">
          <NavItems />
        </nav>
        <UserBox />
      </aside>
      {open && (
        <div className="fixed inset-0 z-40 lg:hidden" role="dialog" aria-label="导航">
          <div className="absolute inset-0 bg-black/50" onClick={() => setOpen(false)} />
          <aside className="absolute inset-y-0 left-0 flex w-64 flex-col bg-white shadow-xl">
            <p className="px-4 py-4"><Logo /></p>
            <nav className="flex-1 overflow-y-auto px-2">
              <NavItems onNavigate={() => setOpen(false)} />
            </nav>
            <UserBox />
          </aside>
        </div>
      )}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center gap-3 border-b border-slate-200 bg-white px-3 py-2 lg:hidden">
          <button
            onClick={() => setOpen(true)}
            aria-label={unread > 0 ? `打开导航（${unread} 条未读）` : '打开导航'}
            className="relative cursor-pointer rounded-md p-2 text-slate-600 hover:bg-slate-100"
          >
            <Icon name="menu" />
            {unread > 0 && <span aria-hidden className="absolute top-1.5 right-1.5 size-2 rounded-full bg-red-600 ring-2 ring-white" />}
          </button>
          <Logo />
        </header>
        <main className={`min-h-0 flex-1 ${fullBleed ? 'overflow-hidden' : 'overflow-y-auto'}`}>
          {fullBleed ? (
            <Outlet />
          ) : (
            <div className="mx-auto max-w-5xl px-4 py-6 pb-[max(1.5rem,env(safe-area-inset-bottom))]">
              <Outlet />
            </div>
          )}
        </main>
      </div>
    </div>
  );
}
