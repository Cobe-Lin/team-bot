/**
 * @fileoverview Global quick-jump command palette (`⌘K` / `Ctrl+K`): jump to
 * pages, chats, bots (opening a DM immediately), projects or theme actions.
 */
import {useEffect, useMemo, useRef, useState} from 'react';
import {useNavigate} from 'react-router';

import {useAuth} from '../auth';
import {useApi} from '../hooks';
import {themeLabel, useTheme} from '../theme';
import type {Bot, ChatDetail, Project} from '../types';
import {useChats} from '../unread';
import {Icon, type IconName} from './icons';
import {NAV} from './Shell';

interface CommandItem {
  id: string;
  group: string;
  label: string;
  hint?: string;
  icon: IconName;
  keywords: string;
  run(): void | Promise<void>;
}

/** Modal quick-switcher triggered by `⌘K` / `Ctrl+K` or the sidebar button. */
export function CommandPalette({open, onClose}: {open: boolean; onClose(): void}) {
  const {user, authed} = useAuth();
  const navigate = useNavigate();
  const chatsCtx = useChats();
  const theme = useTheme();
  // Lazy-fetch only while open so closed state costs zero requests.
  const bots = useApi<Bot[]>(open ? '/api/bots?scope=usable' : null);
  const projects = useApi<Project[]>(open ? '/api/projects' : null);
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(0);
  const [busyId, setBusyId] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!open) return;
    setQuery('');
    setActive(0);
    setBusyId(null);
    requestAnimationFrame(() => inputRef.current?.focus());
  }, [open]);

  const items = useMemo<CommandItem[]>(() => {
    const list: CommandItem[] = [];
    for (const n of NAV) {
      if (n.admin && !user?.is_admin) continue;
      list.push({
        id: `nav:${n.to}`,
        group: '页面导航',
        label: n.label,
        hint: n.admin ? '管理员' : undefined,
        icon: n.icon,
        keywords: `${n.label} ${n.to}`,
        run: () => {
          navigate(n.to);
          onClose();
        },
      });
    }
    for (const c of (chatsCtx?.chats.data ?? []).slice(0, 12)) {
      list.push({
        id: `chat:${c.id}`,
        group: '最近会话',
        label: c.title,
        hint: c.kind === 'group' ? (c.project_name ? `群聊 · ${c.project_name}` : '群聊') : '私聊',
        icon: 'chat',
        keywords: `${c.title} ${c.project_name ?? ''} ${c.last_message}`,
        run: () => {
          navigate(`/chats/${c.id}`);
          onClose();
        },
      });
    }
    for (const b of (bots.data ?? []).filter((x) => x.system_kind !== 'tool').slice(0, 12)) {
      list.push({
        id: `bot:${b.id}`,
        group: '和 Bot 对话',
        label: b.name,
        hint: `${b.harness}${b.model ? ` / ${b.model}` : ''}`,
        icon: 'bot',
        keywords: `${b.name} ${b.description} ${b.harness} ${b.model ?? ''}`,
        run: async () => {
          const chat = await authed<ChatDetail>('/api/chats', {body: {bot_id: b.id}});
          navigate(`/chats/${chat.id}`);
          onClose();
        },
      });
    }
    for (const p of (projects.data ?? []).slice(0, 8)) {
      list.push({
        id: `proj:${p.id}`,
        group: '项目',
        label: p.name,
        hint: `${p.repos.length} 个仓库`,
        icon: 'folder',
        keywords: `${p.name} ${p.description} ${p.path}`,
        run: () => {
          navigate('/projects');
          onClose();
        },
      });
    }
    list.push(
      {
        id: 'act:global-search',
        group: '快捷操作',
        label: '全局搜索聊天记录',
        hint: '跨会话 · 支持时间范围',
        icon: 'search',
        keywords: '全局 搜索 历史 消息 聊天记录 search history',
        run: () => {
          navigate('/chats?globalSearch=1');
          onClose();
        },
      },
      {
        id: 'act:new-bot',
        group: '快捷操作',
        label: '新建 Bot',
        icon: 'plus',
        keywords: '新建 创建 bot 机器人',
        run: () => {
          navigate('/bots/new');
          onClose();
        },
      },
      {
        id: 'act:theme',
        group: '快捷操作',
        label: `切换外观（当前：${themeLabel(theme.mode)}）`,
        icon: theme.mode === 'dark' ? 'moon' : theme.mode === 'light' ? 'sun' : 'monitor',
        keywords: '主题 外观 深色 浅色 dark light theme',
        run: () => {
          theme.cycle();
        },
      },
    );
    return list;
  }, [user?.is_admin, chatsCtx?.chats.data, bots.data, projects.data, navigate, authed, onClose, theme]);

  const matched = useMemo(() => {
    const raw = query.trim();
    const q = raw.toLowerCase();
    if (!q) return items.slice(0, 14);
    const filtered = items.filter((item) => item.keywords.toLowerCase().includes(q)).slice(0, 17);
    const searchAction: CommandItem = {
      id: `act:search-query:${raw}`,
      group: '聊天记录',
      label: `在全部会话中搜索「${raw}」`,
      hint: '支持按时间范围筛选',
      icon: 'search',
      keywords: raw,
      run: () => {
        const params = new URLSearchParams({globalSearch: '1', q: raw});
        navigate(`/chats?${params.toString()}`);
        onClose();
      },
    };
    return [...filtered, searchAction];
  }, [items, query, navigate, onClose]);

  const safeActive = matched.length ? Math.min(active, matched.length - 1) : 0;

  async function execute(item: CommandItem) {
    setBusyId(item.id);
    try {
      await item.run();
    } finally {
      setBusyId(null);
    }
  }

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
      } else if (e.key === 'ArrowDown') {
        e.preventDefault();
        setActive((i) => (matched.length ? (i + 1) % matched.length : 0));
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        setActive((i) => (matched.length ? (i + matched.length - 1) % matched.length : 0));
      } else if (e.key === 'Enter' && !e.isComposing && matched[safeActive]) {
        e.preventDefault();
        void execute(matched[safeActive]);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, matched, safeActive, onClose]);

  if (!open) return null;

  // Group items preserving order.
  const groups: {name: string; entries: {item: CommandItem; index: number}[]}[] = [];
  matched.forEach((item, index) => {
    let g = groups.find((x) => x.name === item.group);
    if (!g) {
      g = {name: item.group, entries: []};
      groups.push(g);
    }
    g.entries.push({item, index});
  });

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/50 px-3 pt-[12vh] backdrop-blur-xs"
      role="dialog"
      aria-modal="true"
      aria-label="快捷跳转"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="w-full max-w-lg overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl">
        <div className="flex items-center gap-2.5 border-b border-slate-200 px-4 py-3">
          <Icon name="search" size={18} className="shrink-0 text-slate-400" />
          <input
            ref={inputRef}
            type="search"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setActive(0);
            }}
            placeholder="搜索页面、会话、Bot 或快捷操作…"
            aria-label="搜索快捷跳转"
            className="min-w-0 flex-1 bg-transparent text-sm text-slate-900 outline-none placeholder:text-slate-400"
          />
          <kbd className="hidden rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 font-mono text-[11px] text-slate-500 sm:inline">
            ESC
          </kbd>
        </div>

        <div className="max-h-[55vh] overflow-y-auto p-2">
          {matched.length === 0 ? (
            <p className="py-8 text-center text-sm text-slate-500">没有找到匹配项</p>
          ) : (
            groups.map((g) => (
              <div key={g.name} className="mb-1.5 last:mb-0">
                <p className="px-2.5 pt-1.5 pb-1 text-[11px] font-medium text-slate-400">{g.name}</p>
                <ul>
                  {g.entries.map(({item, index}) => {
                    const selected = index === safeActive;
                    return (
                      <li key={item.id}>
                        <button
                          type="button"
                          disabled={busyId !== null}
                          onMouseEnter={() => setActive(index)}
                          onClick={() => void execute(item)}
                          className={`flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-sm transition-colors ${
                            selected ? 'bg-slate-100 text-slate-900' : 'text-slate-700 hover:bg-slate-50'
                          }`}
                        >
                          <Icon name={item.icon} size={16} className="shrink-0 text-slate-500" />
                          <span className="min-w-0 flex-1 truncate font-medium">{item.label}</span>
                          {item.hint && (
                            <span className="shrink-0 truncate text-xs text-slate-400">{item.hint}</span>
                          )}
                        </button>
                      </li>
                    );
                  })}
                </ul>
              </div>
            ))
          )}
        </div>

        <div className="flex items-center justify-between border-t border-slate-100 bg-slate-50 px-4 py-2 text-[11px] text-slate-500">
          <span>↑↓ 选择 · Enter 打开</span>
          <span>⌘K / Ctrl+K 随时唤起</span>
        </div>
      </div>
    </div>
  );
}
