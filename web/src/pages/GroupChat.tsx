/**
 * @fileoverview Project group chats: creation, members, per-bot repo and env
 * bindings, and @-mention autocomplete.
 */
import {memo, useCallback, useMemo, useRef, useState} from 'react';
import type {FormEvent, ReactNode, RefObject} from 'react';
import {Link, useNavigate} from 'react-router';

import {useAuth} from '../auth';
import {BypassButton} from '../components/Approvals';
import {ContextControl} from '../components/ContextControl';
import {MemoryButton} from '../components/MemoryPanel';
import {MessageSearch} from '../components/MessageSearch';
import {EnvBindingPicker} from '../components/EnvBindingPicker';
import {Icon} from '../components/icons';
import {Badge, Button, EmptyState, Loading, Modal, Notice, SearchField, Select, TextInput} from '../components/ui';
import {useApi} from '../hooks';
import type {Bot, ChatDetail, ChatMember, ChatMessage, DirectoryUser, EnvVar, Project} from '../types';
import {BotAvatar} from './BotsPage';
import {ChatHeader, chatMessageUrl, ChatsPage, Composer, InitialAvatar, MessageList, useChatStream, usePendingJump} from './ChatsPage';
import type {BusyBot, ComposerHandle, JumpToMessageFn} from './ChatsPage';

/** Checkbox row used by the pickers below. */
function CheckRow({checked, onChange, children}: {checked: boolean; onChange(v: boolean): void; children: ReactNode}) {
  return (
    <label className="flex cursor-pointer items-center gap-2.5 rounded-lg px-2 py-1.5 hover:bg-slate-50">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} className="size-4 accent-indigo-600" />
      {children}
    </label>
  );
}

const toggle = (list: number[], id: number, on: boolean) => (on ? [...list, id] : list.filter((x) => x !== id));

/** Colleagues matching a search box, by name or email. */
function matchUsers(users: DirectoryUser[], query: string): DirectoryUser[] {
  const q = query.trim().toLowerCase();
  if (!q) return users;
  return users.filter((u) => u.display_name.toLowerCase().includes(q) || u.email.toLowerCase().includes(q));
}

/** Name plus email line for a colleague in a picker. */
function UserLabel({user}: {user: DirectoryUser}) {
  return (
    <>
      <InitialAvatar name={user.display_name} size={28} />
      <span className="min-w-0 flex-1">
        <span className="block truncate text-sm font-medium">{user.display_name}</span>
        <span className="block truncate text-xs text-slate-500">{user.email}</span>
      </span>
    </>
  );
}

/** Form that creates a group bound to a project. */
function NewGroupModal({open, onClose}: {open: boolean; onClose(): void}) {
  const {authed, user} = useAuth();
  const navigate = useNavigate();
  const projects = useApi<Project[]>(open ? '/api/projects' : null);
  const bots = useApi<Bot[]>(open ? '/api/bots?scope=usable' : null);
  const users = useApi<DirectoryUser[]>(open ? '/api/users' : null);
  const [title, setTitle] = useState('');
  const [projectId, setProjectId] = useState('');
  const [botIds, setBotIds] = useState<number[]>([]);
  const [userIds, setUserIds] = useState<number[]>([]);
  const [userQuery, setUserQuery] = useState('');
  const others = (users.data ?? []).filter((u) => u.id !== user?.id);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      const chat = await authed<ChatDetail>('/api/chats', {
        body: {
          kind: 'group',
          title,
          project_id: Number(projectId || projects.data?.[0]?.id),
          bot_ids: botIds,
          user_ids: userIds,
        },
      });
      onClose();
      navigate(`/chats/${chat.id}`);
    } catch (err) {
      setError((err as Error).message);
    }
  };

  return (
    <Modal open={open} title="新建群聊" onClose={onClose}>
      {!projects.data || !bots.data ? (
        <Loading />
      ) : projects.data.length === 0 ? (
        <EmptyState title="群聊必须绑定项目">
          先去{' '}
          <a href="/projects" className="text-indigo-600 underline">
            项目
          </a>{' '}
          页新建一个。
        </EmptyState>
      ) : (
        <form onSubmit={submit}>
          <Notice tone="error">{error}</Notice>
          <Select
            label="项目"
            value={projectId || String(projects.data[0].id)}
            onChange={(e) => setProjectId(e.target.value)}
            options={projects.data.map((p) => ({value: String(p.id), label: p.name}))}
          />
          <TextInput label="群名称" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="默认使用项目名" />
          <fieldset className="mb-4">
            <legend className="mb-1 text-sm font-medium text-slate-700">Bot</legend>
            <div className="max-h-48 overflow-y-auto rounded-lg border border-slate-200 p-1">
              {bots.data.length === 0 && <p className="px-2 py-1.5 text-sm text-slate-500">没有可用的 bot</p>}
              {bots.data.map((b) => (
                <CheckRow key={b.id} checked={botIds.includes(b.id)} onChange={(on) => setBotIds((ids) => toggle(ids, b.id, on))}>
                  <BotAvatar bot={b} size={24} />
                  <span className="text-sm">{b.name}</span>
                  {!b.is_owner && <Badge>引用</Badge>}
                </CheckRow>
              ))}
            </div>
          </fieldset>
          <fieldset className="mb-4">
            <legend className="mb-1 text-sm font-medium text-slate-700">
              同事{userIds.length > 0 && <span className="ml-1 font-normal text-slate-500">已选 {userIds.length}</span>}
            </legend>
            <div className="rounded-lg border border-slate-200 p-1">
              {others.length > 5 && <SearchField label="搜索同事" value={userQuery} onChange={(e) => setUserQuery(e.target.value)} className="m-1 bg-white" />}
              <div className="max-h-48 overflow-y-auto">
                {!users.data ? (
                  <Loading />
                ) : others.length === 0 ? (
                  <p className="px-2 py-1.5 text-sm text-slate-500">还没有其他已注册的同事</p>
                ) : (
                  matchUsers(others, userQuery).map((u) => (
                    <CheckRow key={u.id} checked={userIds.includes(u.id)} onChange={(on) => setUserIds((ids) => toggle(ids, u.id, on))}>
                      <UserLabel user={u} />
                    </CheckRow>
                  ))
                )}
              </div>
            </div>
          </fieldset>
          <div className="flex justify-end gap-2">
            <Button onClick={onClose}>取消</Button>
            <Button type="submit" variant="primary">
              创建
            </Button>
          </div>
        </form>
      )}
    </Modal>
  );
}

/** "新建群聊" button for the chat list header. */
export function NewGroupButton() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button size="sm" onClick={() => setOpen(true)}>
        <Icon name="users" size={16} />
        群聊
      </Button>
      <NewGroupModal open={open} onClose={() => setOpen(false)} />
    </>
  );
}

/** Adds a bot or a colleague to the group. */
function AddMemberModal({chat, onClose}: {chat: ChatDetail; onClose(): void}) {
  const {authed} = useAuth();
  const bots = useApi<Bot[]>('/api/bots?scope=usable');
  const users = useApi<DirectoryUser[]>('/api/users');
  const [query, setQuery] = useState('');
  const [email, setEmail] = useState('');
  const [error, setError] = useState<string | null>(null);
  const presentBots = new Set(chat.members.map((m) => m.bot_id).filter(Boolean));
  const presentUsers = new Set(chat.members.map((m) => m.user_id).filter(Boolean));
  const candidates = (users.data ?? []).filter((u) => !presentUsers.has(u.id));

  const add = async (body: {bot_id?: number; user_id?: number; email?: string}) => {
    setError(null);
    try {
      await authed(`/api/chats/${chat.id}/members`, {body});
      onClose();
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <Modal open title="添加成员" onClose={onClose}>
      <Notice tone="error">{error}</Notice>
      <p className="mb-1 text-sm font-medium text-slate-700">添加同事</p>
      {candidates.length > 5 && <SearchField label="搜索同事" value={query} onChange={(e) => setQuery(e.target.value)} className="mb-2" />}
      {!users.data ? (
        <Loading />
      ) : candidates.length === 0 ? (
        <p className="mb-3 text-sm text-slate-500">所有已注册的同事都在群里了</p>
      ) : (
        <ul className="-mx-2 mb-3 max-h-56 overflow-y-auto">
          {matchUsers(candidates, query).map((u) => (
            <li key={u.id}>
              <button
                type="button"
                onClick={() => add({user_id: u.id})}
                className="flex w-full cursor-pointer items-center gap-3 rounded-lg px-2 py-2 text-left hover:bg-slate-50"
              >
                <UserLabel user={u} />
                <Icon name="plus" size={16} className="text-slate-500" />
              </button>
            </li>
          ))}
        </ul>
      )}
      <form
        className="mb-4 flex items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          void add({email});
        }}
      >
        <div className="min-w-0 flex-1 [&>div]:mb-0">
          <TextInput label="按邮箱邀请" type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="name@example.com" required />
        </div>
        <Button type="submit">邀请</Button>
      </form>
      <p className="mb-1 text-sm font-medium text-slate-700">添加 Bot</p>
      {!bots.data ? (
        <Loading />
      ) : (
        <ul className="-mx-2 max-h-64 overflow-y-auto">
          {bots.data
            .filter((b) => !presentBots.has(b.id))
            .map((b) => (
              <li key={b.id}>
                <button
                  type="button"
                  onClick={() => add({bot_id: b.id})}
                  className="flex w-full cursor-pointer items-center gap-3 rounded-lg px-2 py-2 text-left hover:bg-slate-50"
                >
                  <BotAvatar bot={b} size={32} />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-sm font-medium">{b.name}</span>
                    <span className="block truncate text-xs text-slate-500">{b.description || b.harness}</span>
                  </span>
                  {!b.is_owner && <Badge>引用</Badge>}
                </button>
              </li>
            ))}
        </ul>
      )}
    </Modal>
  );
}

/** Edits which repos a bot works in and which project env vars it gets. */
function BindingModal({chat, member, onClose}: {chat: ChatDetail; member: ChatMember; onClose(): void}) {
  const {authed, user} = useAuth();
  const project = useApi<Project>(`/api/projects/${chat.project_id}`);
  const vars = useApi<EnvVar[]>(`/api/env-vars?project_id=${chat.project_id}`);
  const [repoIds, setRepoIds] = useState<number[]>(member.repo_ids);
  const [envIds, setEnvIds] = useState<number[]>(member.env_var_ids);
  const [worktree, setWorktree] = useState(Boolean(member.worktree));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const refs = member.env_groups ?? [];
  const [groups, setGroups] = useState<string[]>(() => refs.filter((r) => r.owner_id === user?.id).map((r) => r.name));
  const foreign = member.env_var_ids.filter((id) => !vars.data?.some((v) => v.id === id));
  const foreignGroups = refs.filter((r) => r.owner_id !== user?.id);

  const save = async () => {
    setError(null);
    setSaving(true);
    try {
      await authed(`/api/chats/${chat.id}/members/${member.id}/binding`, {
        method: 'PUT',
        body: {
          repo_ids: repoIds,
          env_var_ids: envIds,
          env_groups: [...foreignGroups, ...groups.map((name) => ({owner_id: user!.id, name}))],
          worktree: worktree && repoIds.length > 0,
        },
      });
      onClose();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal open title={`${member.name} 在本群的配置`} onClose={onClose}>
      <Notice tone="error">{error ?? project.error ?? vars.error}</Notice>
      {!project.data || !vars.data ? (
        <Loading />
      ) : (
        <>
          <fieldset className="mb-4">
            <legend className="mb-1 text-sm font-medium text-slate-700">工作 repo</legend>
            <p className="mb-1.5 text-xs text-slate-500">
              一个 repo：直接在其中工作；多个或不选：在项目根目录工作，可写范围为所选 repo。写入范围外的路径需要确认。
            </p>
            <div className="rounded-lg border border-slate-200 p-1">
              {project.data.repos.length === 0 && <p className="px-2 py-1.5 text-sm text-slate-500">项目还没有 repo</p>}
              {project.data.repos.map((r) => (
                <CheckRow key={r.id} checked={repoIds.includes(r.id)} onChange={(on) => setRepoIds((ids) => toggle(ids, r.id, on))}>
                  <span className="text-sm font-medium">{r.name}</span>
                  <span className="min-w-0 truncate font-mono text-xs text-slate-500">{r.path}</span>
                </CheckRow>
              ))}
            </div>
          </fieldset>
          <div className="mb-4 rounded-lg border border-slate-200 p-1">
            <label className={`flex items-start gap-2.5 rounded-lg px-2 py-1.5 ${repoIds.length ? 'cursor-pointer hover:bg-slate-50' : 'cursor-not-allowed opacity-60'}`}>
              <input
                type="checkbox"
                checked={worktree && repoIds.length > 0}
                disabled={repoIds.length === 0}
                onChange={(e) => setWorktree(e.target.checked)}
                className="mt-0.5 size-4 accent-indigo-600"
              />
              <span className="min-w-0">
                <span className="block text-sm font-medium">独立工作区（git worktree）</span>
                <span className="block text-xs text-slate-500">
                  为所选 repo 各建一个 worktree，bot 在自己的分支{' '}
                  <code className="break-all font-mono">{member.worktree_branch ?? `team-bot/chat-${chat.id}-bot-${member.bot_id}`}</code>{' '}
                  上工作，多个 bot 同时改同一个 repo 也互不干扰。改动需要再合并回主分支；repo 至少要有一次提交。
                </span>
              </span>
            </label>
          </div>
          <fieldset className="mb-4">
            <legend className="mb-1 text-sm font-medium text-slate-700">项目级环境变量</legend>
            <p className="mb-1.5 text-xs text-slate-500">
              只能绑定你自己在本项目下创建的变量；敏感变量需确认后才能读取。勾选整组时，之后加入该组的变量也会自动带上。
            </p>
            <EnvBindingPicker
              vars={vars.data}
              ids={envIds}
              groups={groups}
              onChange={(next) => {
                setEnvIds(next.ids);
                setGroups(next.groups);
              }}
              empty={
                <>
                  你在本项目下还没有变量，去 <Link to="/env" className="text-indigo-600 underline">环境变量</Link> 页添加。
                </>
              }
            />
            {(foreign.length > 0 || foreignGroups.length > 0) && (
              <p className="mt-1.5 text-xs text-slate-500">
                另有其他成员绑定的 {[foreign.length && `${foreign.length} 个变量`, foreignGroups.length && `${foreignGroups.length} 个变量组`].filter(Boolean).join('、')}会保留。
              </p>
            )}
          </fieldset>
          <div className="flex justify-end gap-2">
            <Button onClick={onClose}>取消</Button>
            <Button variant="primary" onClick={save} disabled={!user || saving}>
              保存
            </Button>
          </div>
        </>
      )}
    </Modal>
  );
}

/** Member list with management actions. */
function MembersPanel({chat, onClose}: {chat: ChatDetail; onClose?(): void}) {
  const {authed, user} = useAuth();
  const navigate = useNavigate();
  const project = useApi<Project>(`/api/projects/${chat.project_id}`);
  const [adding, setAdding] = useState(false);
  const [binding, setBinding] = useState<ChatMember | null>(null);
  const [error, setError] = useState<string | null>(null);
  const repoName = (id: number) => project.data?.repos.find((r) => r.id === id)?.name ?? `#${id}`;
  const me = chat.members.find((m) => m.user_id === user?.id);

  const remove = async (m: ChatMember) => {
    const self = m.id === me?.id;
    if (!confirm(self ? '退出这个群聊？' : `将 ${m.name} 移出群聊？`)) return;
    try {
      await authed(`/api/chats/${chat.id}/members/${m.id}`, {method: 'DELETE'});
      if (self) navigate('/chats', {replace: true});
    } catch (e) {
      setError((e as Error).message);
    }
  };
  const canRemove = (m: ChatMember) => m.id === me?.id || chat.created_by === user?.id || m.added_by === user?.id;

  return (
    <div className="flex h-full flex-col bg-white">
      <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3">
        <h2 className="text-sm font-semibold">成员 · {chat.members.length}</h2>
        <div className="flex gap-1">
          <Button size="sm" variant="primary" onClick={() => setAdding(true)}>
            <Icon name="plus" size={14} />
            添加
          </Button>
          {onClose && (
            <Button size="sm" variant="ghost" onClick={onClose} aria-label="关闭成员面板">
              <Icon name="close" size={16} />
            </Button>
          )}
        </div>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="px-4 pt-3">
          <Notice tone="error">{error}</Notice>
        </div>
        <ul className="px-2 pb-3">
          {chat.members.map((m) => (
            <li key={m.id} className="group flex items-start gap-2.5 rounded-lg px-2 py-2 hover:bg-slate-50">
              {m.bot_id && m.avatar_url ? <BotAvatar bot={{avatar_url: m.avatar_url, name: m.name}} size={32} /> : <InitialAvatar name={m.name} size={32} />}
              <div className="min-w-0 flex-1">
                <p className="flex items-center gap-1.5 text-sm font-medium">
                  <span className="truncate">{m.name}</span>
                  {m.bot_id && <Badge tone="indigo">Bot</Badge>}
                  {m.user_id === chat.created_by && <Badge>群主</Badge>}
                </p>
                {m.bot_id && (
                  <p className="truncate text-xs text-slate-500">
                    {m.repo_ids.length ? m.repo_ids.map(repoName).join('、') : '项目根目录'}
                    {m.worktree && ' · 独立工作区'}
                    {m.env_var_ids.length > 0 && ` · ${m.env_var_ids.length} 个变量`}
                    {(m.env_groups?.length ?? 0) > 0 && ` · ${m.env_groups!.length} 个变量组`}
                  </p>
                )}
              </div>
              <div className="flex shrink-0 gap-0.5">
                {m.bot_id && (
                  <button
                    type="button"
                    aria-label={`配置 ${m.name}`}
                    onClick={() => setBinding(m)}
                    className="cursor-pointer rounded p-1.5 text-slate-500 hover:bg-slate-200 hover:text-slate-800"
                  >
                    <Icon name="settings" size={16} />
                  </button>
                )}
                {canRemove(m) && (
                  <button
                    type="button"
                    aria-label={m.id === me?.id ? '退出群聊' : `移除 ${m.name}`}
                    title={m.id === me?.id ? '退出群聊' : '移出群聊'}
                    onClick={() => remove(m)}
                    className="cursor-pointer rounded p-1.5 text-slate-500 hover:bg-slate-200 hover:text-red-700"
                  >
                    <Icon name="userMinus" size={16} />
                  </button>
                )}
              </div>
            </li>
          ))}
        </ul>
      </div>
      {adding && <AddMemberModal chat={chat} onClose={() => setAdding(false)} />}
      {binding && <BindingModal chat={chat} member={binding} onClose={() => setBinding(null)} />}
    </div>
  );
}

type Candidate = {key: string; label: string; insert: string; avatar?: string | null; bot: boolean};

/**
 * Finds an in-progress `@query` that ends at the caret.
 * @return The query and where its `@` starts, or null.
 */
export function mentionQuery(text: string, caret: number): {query: string; start: number} | null {
  const m = /(^|\s)@([^\s@]{0,20})$/.exec(text.slice(0, caret));
  return m ? {query: m[2], start: caret - m[2].length - 1} : null;
}

/**
 * Wraps `Composer` with `@`-mention autocomplete so mention state changes stay
 * local to the composer and never re-render `GroupView` or `MessageList`.
 */
const GroupComposer = memo(function GroupComposer({
  chatId,
  busy,
  busyBots,
  onSent,
  onStop,
  candidates,
  composerRef,
  quote,
  onQuoteClear,
}: {
  chatId: number;
  busy: boolean;
  busyBots: BusyBot[];
  onSent(msg: ChatMessage): void;
  onStop(botId?: number): void;
  candidates: Candidate[];
  composerRef: RefObject<ComposerHandle | null>;
  quote: ChatMessage | null;
  onQuoteClear(): void;
}) {
  const [mention, setMention] = useState<{query: string; start: number} | null>(null);
  const [mentionDismissed, setMentionDismissed] = useState(false);
  const [active, setActive] = useState(0);
  const mentionRef = useRef<{query: string; start: number} | null>(null);

  const q = mentionDismissed ? null : mention;
  const matches = useMemo(
    () => (q ? candidates.filter((c) => c.label.toLowerCase().includes(q.query.toLowerCase())).slice(0, 8) : []),
    [q, candidates],
  );

  const pick = useCallback(
    (c: Candidate) => {
      const cur = mentionRef.current;
      if (!cur) return;
      composerRef.current?.replaceBeforeCaret(cur.query.length + 1, `@${c.insert} `);
      mentionRef.current = null;
      setMention(null);
      setMentionDismissed(false);
      setActive(0);
    },
    [composerRef],
  );

  const handleBeforeCaretChange = useCallback((before: string) => {
    const next = mentionQuery(before, before.length);
    const prev = mentionRef.current;
    if (prev?.query === next?.query && prev?.start === next?.start) return;
    mentionRef.current = next;
    setMention(next);
    setMentionDismissed(false);
    setActive(0);
  }, []);

  const matchesRef = useRef(matches);
  matchesRef.current = matches;
  const activeRef = useRef(active);
  activeRef.current = active;

  const interceptKeyDown = useCallback(
    (e: globalThis.KeyboardEvent): boolean => {
      const list = matchesRef.current;
      if (!list.length) return false;
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        setActive((i) => (i + (e.key === 'ArrowDown' ? 1 : list.length - 1)) % list.length);
        return true;
      }
      if ((e.key === 'Enter' || e.key === 'Tab') && !e.isComposing) {
        e.preventDefault();
        pick(list[Math.min(activeRef.current, list.length - 1)]);
        return true;
      }
      if (e.key === 'Escape') {
        e.preventDefault();
        setMentionDismissed(true);
        return true;
      }
      return false;
    },
    [pick],
  );

  return (
    <div className="relative">
      {matches.length > 0 && (
        <ul role="listbox" aria-label="提及成员" className="absolute bottom-full left-3 z-10 mb-1 w-64 overflow-hidden rounded-lg border border-slate-200 bg-white py-1 shadow-lg">
          {matches.map((c, i) => (
            <li key={c.key} role="option" aria-selected={i === active}>
              <button
                type="button"
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => pick(c)}
                className={`flex w-full cursor-pointer items-center gap-2 px-3 py-1.5 text-left text-sm ${i === active ? 'bg-indigo-50' : 'hover:bg-slate-50'}`}
              >
                {c.avatar ? <BotAvatar bot={{avatar_url: c.avatar, name: c.label}} size={22} /> : <InitialAvatar name={c.label} size={22} />}
                <span className="truncate">{c.label}</span>
                {c.bot && <Badge tone="indigo">Bot</Badge>}
              </button>
            </li>
          ))}
        </ul>
      )}
      <Composer
        chatId={chatId}
        busy={busy}
        busyBots={busyBots}
        onSent={onSent}
        onStop={onStop}
        placeholder="@ 提及 bot 让它开始工作；Enter 发送"
        composerRef={composerRef}
        quote={quote}
        onQuoteClear={onQuoteClear}
        onBeforeCaretChange={handleBeforeCaretChange}
        interceptKeyDown={interceptKeyDown}
      />
    </div>
  );
});

/** Group conversation: messages, members panel and mention-aware composer. */
export function GroupView({chat, renderCard}: {chat: ChatDetail; renderCard?(msg: ChatMessage): ReactNode}) {
  const {authed} = useAuth();
  const navigate = useNavigate();
  const stream = useChatStream(chat.id, chat.busy_bot_ids, chat.queued_bot_ids);
  const avatars = useMemo(() => new Map(chat.members.filter((m) => m.bot_id).map((m) => [m.bot_id!, m.avatar_url])), [chat]);
  const busyBots: BusyBot[] = useMemo(
    () =>
      chat.members.flatMap((m) =>
        m.bot_id !== null && stream.busy.includes(m.bot_id)
          ? [{id: m.bot_id, name: m.name, avatar_url: m.avatar_url, queued: stream.queued.includes(m.bot_id)}]
          : [],
      ),
    [chat.members, stream.busy, stream.queued],
  );
  const stopBot = useCallback(
    (botId?: number) => {
      void authed(`/api/chats/${chat.id}/interrupt`, {
        body: botId === undefined ? {} : {bot_id: botId},
      }).catch(() => undefined);
    },
    [authed, chat.id],
  );
  const [panel, setPanel] = useState(false);
  const [searching, setSearching] = useState(false);
  const jumpRef = useRef<JumpToMessageFn | null>(null);
  const searchQueryRef = useRef('');
  usePendingJump(Boolean(stream.messages), jumpRef);
  const [recalledTexts, setRecalledTexts] = useState<Record<number, string>>({});
  const [quote, setQuote] = useState<ChatMessage | null>(null);
  const composerRef = useRef<ComposerHandle>(null);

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
  const clearQuote = useCallback(() => setQuote(null), []);

  const candidates: Candidate[] = useMemo(
    () => [
      {key: 'all', label: '所有人', insert: '所有人', bot: false},
      ...chat.members
        .filter((m) => m.bot_id)
        .map((m) => ({key: `b${m.id}`, label: m.name, insert: m.name, avatar: m.avatar_url, bot: true})),
      ...chat.members
        .filter((m) => m.user_id)
        .map((m) => ({key: `u${m.id}`, label: m.name, insert: m.name, bot: false})),
    ],
    [chat],
  );

  return (
    <div className="flex h-full">
      <div className="flex min-w-0 flex-1 flex-col">
        <ChatHeader
          chat={chat}
          busy={stream.busy}
          queued={stream.queued}
          connected={stream.connected}
          actions={
            <>
              <ContextControl
                chatId={chat.id}
                messages={stream.messages}
                busy={stream.busy.length > 0}
                busyBotIds={stream.busy}
                bots={chat.members.flatMap((m) => (m.bot_id === null ? [] : [{id: m.bot_id, name: m.name}]))}
              />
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
              <Button
                size="sm"
                variant="ghost"
                onClick={() => setPanel((v) => !v)}
                aria-label="成员"
                aria-pressed={panel}
                title={panel ? '收起成员列表' : '查看成员列表'}
                className="aria-pressed:bg-slate-200 aria-pressed:text-slate-900"
              >
                <Icon name="users" size={18} />
                <span className="hidden sm:inline">{chat.members.length}</span>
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
            renderCard={renderCard}
            onQuote={setQuote}
            onStopBot={stopBot}
            onRecalled={handleRecalled}
            recalledTexts={recalledTexts}
            onReedit={handleReedit}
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
            chatTitle={chat.title}
            onHighlight={(q) => {
              searchQueryRef.current = q;
            }}
            jump={(id) => jumpRef.current?.(id, searchQueryRef.current) ?? Promise.resolve(false)}
            onOpenChatMessage={(cid, mid, kw) => navigate(chatMessageUrl(cid, mid, kw))}
            onClose={() => setSearching(false)}
          />
        )}
        <GroupComposer
          chatId={chat.id}
          busy={stream.busy.length > 0}
          busyBots={busyBots}
          onSent={stream.upsert}
          onStop={stopBot}
          candidates={candidates}
          composerRef={composerRef}
          quote={quote}
          onQuoteClear={clearQuote}
        />
      </div>
      {panel && (
        <>
          <aside className="hidden w-72 shrink-0 border-l border-slate-200 lg:block">
            <MembersPanel chat={chat} onClose={() => setPanel(false)} />
          </aside>
          <div className="fixed inset-0 z-40 flex justify-end bg-black/50 lg:hidden" onClick={() => setPanel(false)}>
            <div className="h-full w-[min(20rem,100%)]" onClick={(e) => e.stopPropagation()}>
              <MembersPanel chat={chat} onClose={() => setPanel(false)} />
            </div>
          </div>
        </>
      )}
    </div>
  );
}

/** The chats route with group support wired in. */
export function ChatsRoute({renderCard}: {renderCard?(msg: ChatMessage): ReactNode}) {
  return (
    <ChatsPage
      listActions={<NewGroupButton />}
      renderGroup={(chat) => <GroupView key={chat.id} chat={chat} renderCard={renderCard} />}
    />
  );
}
