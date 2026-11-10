/**
 * @fileoverview Bot market: browse public bots, fork them, manage your own.
 */
import {useRef, useState} from 'react';
import {Link, useNavigate, useSearchParams} from 'react-router';

import {useAuth} from '../auth';
import {Icon} from '../components/icons';
import {Badge, Button, Card, EmptyState, Loading, Notice, PageHeader} from '../components/ui';
import {useApi} from '../hooks';
import type {Bot} from '../types';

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
  const params = new URLSearchParams({scope});
  if (q) params.set('q', q);
  const bots = useApi<Bot[]>(`/api/bots?${params}`);
  const [error, setError] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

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
        <div role="tablist" className="inline-flex rounded-lg bg-slate-100 p-0.5">
          {(['market', 'mine'] as const).map((s) => (
            <button
              key={s}
              role="tab"
              aria-selected={scope === s}
              onClick={() => setScope(s)}
              className={`cursor-pointer rounded-md px-3 py-1 text-sm ${scope === s ? 'bg-white font-medium shadow-sm' : 'text-slate-600'}`}
            >
              {s === 'market' ? '市场' : '我的'}
            </button>
          ))}
        </div>
        <input
          type="search"
          aria-label="搜索"
          placeholder="搜索名称或描述"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          className="min-w-0 flex-1 rounded-xl border border-slate-200 bg-slate-100 px-3 py-2 text-base outline-none placeholder:text-slate-500 focus:border-slate-400 focus:bg-white sm:max-w-xs sm:text-sm"
        />
      </div>
      <Notice tone="error">{error ?? bots.error}</Notice>
      {!bots.data ? (
        <Loading />
      ) : bots.data.length === 0 ? (
        <EmptyState title={scope === 'mine' ? '还没有 Bot' : '市场里还没有公开的 Bot'}>
          {scope === 'mine' ? '新建一个，或去市场 Fork 一个。' : '把你的 Bot 设为公开即可出现在这里。'}
        </EmptyState>
      ) : (
        <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {bots.data.map((bot) => (
            <li key={bot.id}>
              <Card className="flex h-full flex-col p-4">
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
                <div className="mt-3 flex gap-2">
                  {bot.can_edit ? (
                    <Button size="sm" onClick={() => navigate(`/bots/${bot.id}`)}>
                      编辑
                    </Button>
                  ) : (
                    !bot.system_kind && (
                      <Button size="sm" onClick={() => void fork(bot)}>
                        Fork
                      </Button>
                    )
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
