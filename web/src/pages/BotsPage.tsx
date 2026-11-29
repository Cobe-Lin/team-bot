/**
 * @fileoverview Bot market: browse public bots, fork them, manage your own.
 */
import {useMemo, useRef, useState} from 'react';
import {Link, useNavigate, useSearchParams} from 'react-router';

import {useAuth} from '../auth';
import {Icon} from '../components/icons';
import {Badge, Button, Card, EmptyState, Loading, Notice, PageHeader, PillSelect, SearchField, Segmented} from '../components/ui';
import {useApi} from '../hooks';
import type {Bot, ChatDetail} from '../types';

type Scope = 'market' | 'mine';

/** Round avatar image for a bot. */
export function BotAvatar({bot, size = 40}: {bot: Pick<Bot, 'avatar_url' | 'name'>; size?: number}) {
  return (
    <img
      src={bot.avatar_url}
      alt=""
      width={size}
      height={size}
      className="shrink-0 rounded-full bg-slate-100 object-cover"
      style={{width: size, height: size}}
    />
  );
}

/** Lists bots with market / mine tabs and search. */
export function BotsPage() {
  const {authed} = useAuth();
  const navigate = useNavigate();
  const [search, setSearch] = useSearchParams();
  // Kept in the URL so returning from a bot's page lands on the same tab.
  const scope: Scope = search.get('scope') === 'mine' ? 'mine' : 'market';
  const setScope = (s: Scope) => setSearch(s === 'mine' ? {scope: 'mine'} : {}, {replace: true});
  const [q, setQ] = useState('');
  const [harnessFilter, setHarnessFilter] = useState('');
  const [chattingId, setChattingId] = useState<number | null>(null);
  const params = new URLSearchParams({scope});
  if (q) params.set('q', q);
  const bots = useApi<Bot[]>(`/api/bots?${params}`);
  const [error, setError] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const harnesses = useMemo(() => {
    const set = new Set((bots.data ?? []).map((b) => b.harness).filter(Boolean));
    return [...set].sort();
  }, [bots.data]);

  const shown = useMemo(
    () => (bots.data ?? []).filter((b) => !harnessFilter || b.harness === harnessFilter),
    [bots.data, harnessFilter],
  );

  async function startChat(bot: Bot) {
    setError(null);
    setChattingId(bot.id);
    try {
      const chat = await authed<ChatDetail>('/api/chats', {body: {bot_id: bot.id}});
      navigate(`/chats/${chat.id}`);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setChattingId(null);
    }
  }

  async function fork(bot: Bot) {
    setError(null);
    try {
      const copy = await authed<Bot>(`/api/bots/${bot.id}/fork`, {method: 'POST'});
      navigate(`/bots/${copy.id}`);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function importFile(file: File) {
    setError(null);
    try {
      const data: unknown = JSON.parse(await file.text());
      const bot = await authed<Bot>('/api/bots/import', {body: data});
      navigate(`/bots/${bot.id}`);
    } catch (e) {
      setError(e instanceof SyntaxError ? '导入文件不是有效的 JSON' : (e as Error).message);
    }
  }

  return (
    <section>
      <PageHeader
        title="Bot 市场"
        subtitle="Bot 是带有运行时、规范和权限配置的 AI 同事。"
        actions={
          <>
            <input
              ref={fileRef}
              type="file"
              accept="application/json,.json"
              className="hidden"
              aria-label="导入文件"
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) void importFile(f);
                e.target.value = '';
              }}
            />
            <Button onClick={() => fileRef.current?.click()}>
              <Icon name="upload" size={16} />
              导入
            </Button>
            <Button variant="primary" onClick={() => navigate('/bots/new')}>
              <Icon name="plus" size={16} />
              新建 Bot
            </Button>
          </>
        }
      />
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <Segmented
          label="范围"
          options={[
            {id: 'market', label: '市场'},
            {id: 'mine', label: '我的'},
          ]}
          value={scope}
          onChange={setScope}
        />
        <SearchField
          label="搜索名称或描述"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          className="flex-1 basis-48 sm:max-w-xs"
        />
        {harnesses.length > 1 && (
          <PillSelect
            aria-label="按引擎筛选"
            value={harnessFilter}
            onChange={(e) => setHarnessFilter(e.target.value)}
          >
            <option value="">全部引擎</option>
            {harnesses.map((h) => (
              <option key={h} value={h}>
                {h}
              </option>
            ))}
          </PillSelect>
        )}
      </div>
      <Notice tone="error">{error ?? bots.error}</Notice>
      {!bots.data ? (
        <Loading />
      ) : shown.length === 0 ? (
        <EmptyState title={harnessFilter ? '该引擎下暂无 Bot' : scope === 'mine' ? '还没有 Bot' : '市场里还没有公开的 Bot'}>
          {harnessFilter ? '切换引擎筛选试试。' : scope === 'mine' ? '新建一个，或去市场 Fork 一个。' : '把你的 Bot 设为公开即可出现在这里。'}
        </EmptyState>
      ) : (
        <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {shown.map((bot) => (
            <li key={bot.id}>
              <Card className="flex h-full flex-col p-4 transition-colors hover:border-slate-300">
                <div className="flex items-start gap-3">
                  <BotAvatar bot={bot} />
                  <div className="min-w-0 flex-1">
                    <Link to={`/bots/${bot.id}`} className="block truncate font-medium text-slate-900 hover:text-indigo-600">
                      {bot.name}
                    </Link>
                    <p className="truncate text-xs text-slate-500">
                      {bot.system_kind ? '系统内置' : (bot.owner_name ?? '')} · {bot.harness}
                      {bot.model ? ` / ${bot.model}` : ''}
                    </p>
                  </div>
                  {bot.system_kind === 'tool' ? (
                    <Badge tone="amber">后台</Badge>
                  ) : bot.system_kind ? (
                    <Badge tone="indigo">内置</Badge>
                  ) : bot.visibility === 'public' ? (
                    <Badge tone="emerald">公开</Badge>
                  ) : (
                    <Badge>私有</Badge>
                  )}
                </div>
                <div className="mt-2 flex-1">
                  <p className="line-clamp-3 text-sm text-slate-600">{bot.description || '暂无描述'}</p>
                </div>
                {bot.extensions.length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-1">
                    {bot.extensions.map((e) => (
                      <Badge key={e.id} tone={e.kind === 'plugin' ? 'indigo' : 'slate'}>{e.name}</Badge>
                    ))}
                  </div>
                )}
                <div className="mt-3 flex flex-wrap gap-1.5">
                  {bot.can_use && bot.system_kind !== 'tool' && (
                    <Button
                      size="sm"
                      variant="secondary"
                      disabled={chattingId === bot.id}
                      onClick={() => void startChat(bot)}
                      className="hover:border-slate-900 hover:bg-slate-900 hover:text-white"
                    >
                      <Icon name="chat" size={14} />
                      {chattingId === bot.id ? '打开中…' : '去对话'}
                    </Button>
                  )}
                  {bot.can_edit && (
                    <Button size="sm" variant="ghost" onClick={() => navigate(`/bots/${bot.id}`)}>
                      编辑
                    </Button>
                  )}
                  {!bot.is_owner && !bot.system_kind && (
                    <Button size="sm" variant="ghost" onClick={() => void fork(bot)}>
                      Fork
                    </Button>
                  )}
                </div>
              </Card>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
