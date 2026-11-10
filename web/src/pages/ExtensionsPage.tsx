/**
 * @fileoverview Skill and plugin market: the skills and plugins installed on
 * this server. Installing or creating new ones goes through the 「Skill 助手」
 * system bot, whose confirm cards add them here.
 */
import {useState} from 'react';
import {Link, useNavigate, useSearchParams} from 'react-router';

import {useAuth} from '../auth';
import {Icon} from '../components/icons';
import {Badge, Button, Card, EmptyState, Loading, Notice, PageHeader} from '../components/ui';
import {useApi} from '../hooks';
import type {Bot, ChatDetail, Extension, SkillJob} from '../types';

type Tab = 'skill' | 'plugin';

const TABS: {id: Tab; label: string}[] = [
  {id: 'skill', label: 'Skill'},
  {id: 'plugin', label: '插件'},
];

/** System kind of the bot that installs and creates skills and plugins. */
export const SKILL_BOT_KIND = 'skill_bot';

/** Chinese labels for the skill-job states. */
export const JOB_STATUS: Record<SkillJob['status'], {label: string; tone: 'slate' | 'amber' | 'emerald' | 'red' | 'indigo'}> = {
  queued: {label: '排队中', tone: 'slate'},
  running: {label: '生成中', tone: 'amber'},
  done: {label: '待确认', tone: 'indigo'},
  failed: {label: '失败', tone: 'red'},
  accepted: {label: '已保存', tone: 'emerald'},
};

/** Explains what the import notes mean. */
export const NOTE_TEXT: Record<string, string> = {
  hooks_removed: '插件里的 hooks 已被移除：平台不运行插件 hooks。',
  has_mcp: '插件自带 MCP 服务器，挂载它的 bot 会自动启动这些服务器，不经过审批。',
};

/** Kind badge: skills are slate, plugins indigo. */
export function KindBadge({kind}: {kind: Extension['kind']}) {
  return <Badge tone={kind === 'plugin' ? 'indigo' : 'slate'}>{kind === 'plugin' ? '插件' : 'Skill'}</Badge>;
}

/** Chinese names of what an extension can bundle. */
const PART_LABELS: Record<string, string> = {
  skills: 'Skill',
  commands: '命令',
  agents: '子代理',
  mcp_stdio: '本地 MCP',
  mcp_remote: '远程 MCP',
  lsp: 'LSP',
  hooks: 'hooks',
};

/** One line such as 「3 个 Skill · 2 个命令」 describing a plugin's contents. */
export function partsText(parts: Record<string, number> | undefined): string {
  return Object.entries(parts ?? {})
    .filter(([, n]) => n > 0)
    .map(([k, n]) => `${n} 个${/^[A-Za-z]/.test(PART_LABELS[k] ?? k) ? " " : ""}${PART_LABELS[k] ?? k}`)
    .join(' · ');
}

/** Which harnesses can mount the extension: all of them, or a short list. */
export function HarnessNote({harnesses}: {harnesses: string[] | null | undefined}) {
  if (!harnesses) return <span className="text-xs text-slate-600">所有 harness 可用</span>;
  return (
    <span className="flex flex-wrap items-center gap-1 text-xs text-slate-600">
      仅
      {harnesses.map((h) => (
        <Badge key={h} tone="amber">
          {h}
        </Badge>
      ))}
      可用
    </span>
  );
}

/** Opens (or reuses) a DM with the Skill 助手 system bot. */
export function useSkillBotChat() {
  const {authed} = useAuth();
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function open() {
    setBusy(true);
    setError(null);
    try {
      const bots = await authed<Bot[]>('/api/bots?scope=usable');
      const bot = bots.find((b) => b.system_kind === SKILL_BOT_KIND);
      if (!bot) throw new Error('没有找到「Skill 助手」，请联系管理员');
      const chat = await authed<ChatDetail>('/api/chats', {body: {bot_id: bot.id}});
      navigate(`/chats/${chat.id}`);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return {open, busy, error};
}

/** Lists the skills and plugins installed on this server. */
export function ExtensionsPage() {
  const {user, authed} = useAuth();
  const [params, setParams] = useSearchParams();
  const tab: Tab = params.get('tab') === 'plugin' ? 'plugin' : 'skill';
  const [category, setCategory] = useState('');
  const [q, setQ] = useState('');
  const query = new URLSearchParams({scope: 'all', kind: tab});
  if (category) query.set('category', category);
  if (q) query.set('q', q);
  const extensions = useApi<Extension[]>(`/api/extensions?${query}`);
  const categories = useApi<string[]>('/api/extensions/categories');
  const skillBot = useSkillBotChat();
  const [error, setError] = useState<string | null>(null);

  async function remove(x: Extension) {
    if (!confirm(`删除「${x.title || x.name}」？已挂载它的 bot 会自动卸载。`)) return;
    setError(null);
    try {
      await authed(`/api/extensions/${x.id}`, {method: 'DELETE'});
      extensions.reload();
      categories.reload();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  return (
    <section>
      <PageHeader
        title="Skill 与插件"
        subtitle="服务器上已安装的 skill 和插件，在 bot 设置里挂载即可使用。"
        actions={
          <Button variant="primary" onClick={() => void skillBot.open()} disabled={skillBot.busy}>
            <Icon name="chat" size={16} />
            找 Skill 助手安装
          </Button>
        }
      />
      <Notice tone="info">
        想安装开源 skill / 插件，或者按需求新写一个？在私聊里告诉「Skill 助手」，它会搜索、预览并生成确认卡片，确认后就会出现在这里。
      </Notice>
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <div role="tablist" className="inline-flex rounded-lg bg-slate-100 p-0.5">
          {TABS.map((t) => (
            <button
              key={t.id}
              role="tab"
              aria-selected={tab === t.id}
              onClick={() => setParams(t.id === 'skill' ? {} : {tab: t.id}, {replace: true})}
              className={`cursor-pointer rounded-md px-3 py-1 text-sm ${tab === t.id ? 'bg-white font-medium shadow-sm' : 'text-slate-600'}`}
            >
              {t.label}
            </button>
          ))}
        </div>
        <select
          aria-label="分类"
          value={category}
          onChange={(e) => setCategory(e.target.value)}
          className="cursor-pointer rounded-xl border border-slate-200 bg-slate-100 px-2 py-2 text-sm"
        >
          <option value="">全部分类</option>
          {categories.data?.map((c) => (
            <option key={c}>{c}</option>
          ))}
        </select>
        <input
          type="search"
          aria-label="搜索"
          placeholder="搜索名称或描述"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          className="min-w-0 flex-1 basis-40 rounded-xl border border-slate-200 bg-slate-100 px-3 py-2 text-base placeholder:text-slate-500 outline-none focus:border-slate-400 focus:bg-white sm:text-sm"
        />
      </div>
      <Notice tone="error">{error ?? skillBot.error ?? extensions.error}</Notice>
      {extensions.data === undefined ? (
        <Loading />
      ) : extensions.data.length === 0 ? (
        <EmptyState title={q || category ? '没有匹配的条目' : tab === 'plugin' ? '还没有安装插件' : '还没有安装 skill'}>
          告诉「Skill 助手」你需要什么，它会帮你找到并安装。
        </EmptyState>
      ) : (
        <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {extensions.data.map((x) => (
            <li key={x.id}>
              <Card className="flex h-full flex-col p-4">
                <Link to={`/skills/${x.id}`} className="block cursor-pointer text-left">
                  <div className="mb-1 flex flex-wrap items-center gap-1.5">
                    <KindBadge kind={x.kind} />
                    {x.category && <Badge>{x.category}</Badge>}
                    {x.is_preset && <Badge tone="amber">内置</Badge>}
                    {x.owner_id === user?.id && (
                      <Badge tone={x.visibility === 'public' ? 'emerald' : 'slate'}>{x.visibility === 'public' ? '公开' : '私有'}</Badge>
                    )}
                  </div>
                  <h3 className="font-medium text-slate-900">{x.title || x.name}</h3>
                  <p className="font-mono text-xs text-slate-500">{x.name}</p>
                  <p className="mt-1 line-clamp-2 text-sm text-slate-600">{x.description}</p>
                </Link>
                {x.kind === 'plugin' && (
                  <div className="mt-2 space-y-1">
                    {partsText(x.components) && <p className="text-xs text-slate-600">{partsText(x.components)}</p>}
                    <HarnessNote harnesses={x.harnesses} />
                  </div>
                )}
                <div className="mt-auto flex items-center justify-between pt-3 text-xs text-slate-500">
                  <span>{x.is_preset ? '内置' : x.owner_name}</span>
                  {x.can_edit && !x.is_preset && (
                    <Button size="sm" variant="ghost" aria-label={`删除 ${x.name}`} onClick={() => void remove(x)}>
                      删除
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
