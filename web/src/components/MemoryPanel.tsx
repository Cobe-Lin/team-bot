/**
 * @fileoverview Long-term memory management: shared project memories (groups &
 * project cards) and private per-user bot memories (DMs & bot detail pages).
 */
import {useMemo, useState} from 'react';

import {useAuth} from '../auth';
import {useApi} from '../hooks';
import {useRealtime} from '../realtime';
import type {ChatDetail, Memory, MemoryExtractResult, MemoryList} from '../types';
import {Icon} from './icons';
import {Markdown} from './Markdown';
import {Badge, Button, Card, Loading, Modal, Notice, SearchField, Select, TextArea, TextInput} from './ui';

const SOURCE_META: Record<Memory['source'], {label: string; tone: 'indigo' | 'emerald' | 'slate'}> = {
  auto: {label: '自动提炼', tone: 'indigo'},
  bot: {label: 'Bot 记录', tone: 'emerald'},
  manual: {label: '手动添加', tone: 'slate'},
};

function formatTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleString('zh-CN', {month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit'});
}

function summarizeExtract(res: MemoryExtractResult): string {
  const parts = [
    res.added > 0 ? `新增 ${res.added} 条` : '',
    res.updated > 0 ? `更新 ${res.updated} 条` : '',
    res.deleted > 0 ? `清理 ${res.deleted} 条` : '',
  ].filter(Boolean);
  return parts.length > 0 ? `已从近期对话提炼记忆：${parts.join('、')}` : '近期对话没有需要新增或更新的长期记忆';
}

interface EditorDraft {
  id: number | null;
  category: string;
  title: string;
  content: string;
}

/** Inline form to create or edit one memory entry. */
function MemoryForm({
  initial,
  categories,
  saving,
  onSave,
  onCancel,
}: {
  initial: EditorDraft;
  categories: string[];
  saving: boolean;
  onSave(draft: EditorDraft): void;
  onCancel(): void;
}) {
  const [category, setCategory] = useState(initial.category);
  const [title, setTitle] = useState(initial.title);
  const [content, setContent] = useState(initial.content);
  const options = useMemo(() => {
    const base = [{value: '', label: '未分类'}, ...categories.map((c) => ({value: c, label: c}))];
    if (category && !categories.includes(category)) {
      base.splice(1, 0, {value: category, label: category});
    }
    return base;
  }, [categories, category]);

  const submit = () => {
    if (saving || !title.trim() || !content.trim()) return;
    onSave({id: initial.id, category, title: title.trim(), content: content.trim()});
  };

  return (
    <div
      role="region"
      aria-label={initial.id === null ? '新增记忆' : '编辑记忆'}
      className="mb-4 rounded-xl border border-slate-200 bg-slate-50/70 p-4"
    >
      <div className="grid gap-x-4 sm:grid-cols-[11rem_1fr]">
        <Select
          label="分类"
          value={category}
          onChange={(e) => setCategory(e.target.value)}
          options={options}
        />
        <TextInput
          label="标题"
          required
          maxLength={120}
          placeholder="例如：数据库迁移约定 / 回复风格偏好"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.nativeEvent.isComposing) {
              e.preventDefault();
              submit();
            }
          }}
        />
      </div>
      <TextArea
        label="内容"
        required
        rows={4}
        maxLength={4000}
        placeholder="写下需要跨话题长期记住的要点（支持 Markdown；不要写密码或 API Key）"
        value={content}
        onChange={(e) => setContent(e.target.value)}
      />
      <div className="flex justify-end gap-2">
        <Button size="sm" onClick={onCancel} disabled={saving}>
          取消
        </Button>
        <Button size="sm" variant="primary" onClick={submit} disabled={saving || !title.trim() || !content.trim()}>
          {saving ? '保存中…' : initial.id === null ? '添加' : '保存'}
        </Button>
      </div>
    </div>
  );
}

/**
 * Shared memory manager body used inside both modals (chat header, projects
 * page) and inline cards (bot detail page).
 */
function MemoryManager({
  path,
  extractPath,
  hint,
  emptyHint,
}: {
  path: string;
  extractPath?: string;
  hint: string;
  emptyHint: string;
}) {
  const {authed} = useAuth();
  const list = useApi<MemoryList>(path);
  const [query, setQuery] = useState('');
  const [draft, setDraft] = useState<EditorDraft | null>(null);
  const [saving, setSaving] = useState(false);
  const [extracting, setExtracting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);

  const data = list.data;
  const {reload} = list;

  useRealtime((e) => {
    if (e.type !== 'memory.updated' || !data) return;
    if (data.scope === 'project' && e.scope === 'project' && e.project_id === data.project_id) {
      reload();
    } else if (data.scope === 'bot' && e.scope === 'bot' && e.bot_id === data.bot_id) {
      reload();
    }
  });

  const q = query.trim().toLowerCase();
  const visible = useMemo(() => {
    const items = data?.items ?? [];
    if (!q) return items;
    return items.filter((m) => `${m.category} ${m.title} ${m.content}`.toLowerCase().includes(q));
  }, [data, q]);

  const save = async (next: EditorDraft) => {
    setSaving(true);
    setError(null);
    setInfo(null);
    try {
      if (next.id === null) {
        await authed<Memory>(path, {
          body: {title: next.title, content: next.content, category: next.category},
        });
      } else {
        await authed<Memory>(`/api/memories/${next.id}`, {
          method: 'PATCH',
          body: {title: next.title, content: next.content, category: next.category},
        });
      }
      setDraft(null);
      reload();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSaving(false);
    }
  };

  const remove = async (m: Memory) => {
    if (!confirm(`删除记忆「${m.title}」？`)) return;
    setError(null);
    setInfo(null);
    try {
      await authed(`/api/memories/${m.id}`, {method: 'DELETE'});
      reload();
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const extract = async () => {
    if (!extractPath) return;
    setExtracting(true);
    setError(null);
    setInfo(null);
    try {
      const res = await authed<MemoryExtractResult>(extractPath, {method: 'POST'});
      setInfo(summarizeExtract(res));
      reload();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setExtracting(false);
    }
  };

  return (
    <div>
      <p className="text-sm text-slate-600">{hint}</p>
      <div className="mt-3 mb-3 flex flex-wrap items-center gap-2">
        {(data?.items.length ?? 0) > 3 && (
          <SearchField
            label="搜索记忆"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            className="min-w-44 flex-1 bg-white"
          />
        )}
        <div className="ml-auto flex flex-wrap items-center gap-2">
          {extractPath && (
            <Button size="sm" onClick={() => void extract()} disabled={extracting}>
              <Icon name="sparkles" size={14} />
              {extracting ? '提炼中…' : '从对话提炼'}
            </Button>
          )}
          <Button
            size="sm"
            variant="primary"
            disabled={draft !== null}
            onClick={() => {
              setError(null);
              setInfo(null);
              setDraft({id: null, category: data?.categories[0] ?? '', title: '', content: ''});
            }}
          >
            <Icon name="plus" size={14} />
            新增记忆
          </Button>
        </div>
      </div>

      <Notice tone="error">{error ?? list.error}</Notice>
      <Notice tone="info">{info}</Notice>

      {draft && (
        <MemoryForm
          key={draft.id ?? 'new'}
          initial={draft}
          categories={data?.categories ?? []}
          saving={saving}
          onSave={(next) => void save(next)}
          onCancel={() => setDraft(null)}
        />
      )}

      {data === undefined ? (
        <Loading />
      ) : data.items.length === 0 ? (
        <p className="rounded-xl bg-slate-50 px-4 py-6 text-center text-sm text-slate-500">{emptyHint}</p>
      ) : visible.length === 0 ? (
        <p className="py-6 text-center text-sm text-slate-500">没有匹配「{query.trim()}」的记忆</p>
      ) : (
        <ul className="divide-y divide-slate-200">
          {visible.map((m) => {
            const src = SOURCE_META[m.source] ?? SOURCE_META.manual;
            return (
              <li key={m.id} className="py-3 first:pt-1 last:pb-0">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0 flex-1">
                    <p className="flex flex-wrap items-center gap-1.5">
                      <span className="font-medium break-words text-slate-900">{m.title}</span>
                      {m.category && <Badge tone="amber">{m.category}</Badge>}
                      <Badge tone={src.tone}>
                        {src.label}
                        {m.created_by_name ? ` · ${m.created_by_name}` : ''}
                      </Badge>
                    </p>
                    <p className="mt-0.5 text-xs text-slate-500">更新于 {formatTime(m.updated_at)}</p>
                  </div>
                  <div className="flex shrink-0 items-center gap-1">
                    <Button
                      size="sm"
                      variant="ghost"
                      aria-label={`编辑记忆 ${m.title}`}
                      onClick={() => {
                        setError(null);
                        setInfo(null);
                        setDraft({id: m.id, category: m.category, title: m.title, content: m.content});
                      }}
                    >
                      编辑
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      aria-label={`删除记忆 ${m.title}`}
                      onClick={() => void remove(m)}
                    >
                      删除
                    </Button>
                  </div>
                </div>
                <div className="mt-1.5 text-sm text-slate-700">
                  <Markdown>{m.content}</Markdown>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

/** Modal managing project-level or personal bot-level memories. */
export function MemoryModal({
  open,
  title,
  path,
  extractPath,
  hint,
  emptyHint,
  onClose,
}: {
  open: boolean;
  title: string;
  path: string;
  extractPath?: string;
  hint: string;
  emptyHint: string;
  onClose(): void;
}) {
  return (
    <Modal open={open} wide title={title} onClose={onClose}>
      {open && <MemoryManager path={path} extractPath={extractPath} hint={hint} emptyHint={emptyHint} />}
    </Modal>
  );
}

/** Chat header button opening the chat's automatic memory modal (project or personal bot). */
export function MemoryButton({chat}: {chat: ChatDetail}) {
  const [open, setOpen] = useState(false);
  const isGroup = chat.kind === 'group';
  const title = isGroup
    ? `${chat.project_name ? `项目「${chat.project_name}」` : '项目'}记忆`
    : `与 ${chat.title || 'Bot'} 的个人记忆`;
  const hint = isGroup
    ? '项目级记忆对本项目下的所有群聊与 Bot 自动生效。对话中 Bot 会自主维护，后台也会自动提炼长期要点。'
    : '个人私聊记忆仅对你与该 Bot 的私聊生效，跨新话题持久保留，不会泄露给其他用户。';
  const emptyHint = isGroup
    ? '还没有项目记忆。正常在群里沟通即可自动沉淀，也可以点击上方手动添加。'
    : '还没有个人记忆。在私聊里交流或说出你的偏好后会自动记住，也可以手动添加。';

  return (
    <>
      <Button
        size="sm"
        variant="ghost"
        onClick={() => setOpen(true)}
        aria-label={isGroup ? '项目记忆' : '个人记忆'}
        title={title}
      >
        <Icon name="brain" size={16} />
        <span className="hidden lg:inline">记忆</span>
      </Button>
      <MemoryModal
        open={open}
        title={title}
        path={`/api/chats/${chat.id}/memories`}
        extractPath={`/api/chats/${chat.id}/memories/extract`}
        hint={hint}
        emptyHint={emptyHint}
        onClose={() => setOpen(false)}
      />
    </>
  );
}

/** Card showing the current user's personal DM memories with one bot (Bot detail page). */
export function BotMemories({botId, botName}: {botId: number; botName: string}) {
  return (
    <Card className="p-5">
      <h2 className="flex items-center gap-2 font-medium text-slate-900">
        <Icon name="brain" size={16} />
        个人私聊记忆
      </h2>
      <div className="mt-1">
        <MemoryManager
          path={`/api/bots/${botId}/memories`}
          hint={`仅对你与 ${botName} 的个人私聊生效，跨新话题持久保留，其他用户看不到你的记忆。`}
          emptyHint={`你和 ${botName} 还没有个人记忆。私聊中会自动积累，也可以在这里手动维护。`}
        />
      </div>
    </Card>
  );
}
