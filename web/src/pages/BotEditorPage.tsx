/**
 * @fileoverview Create or edit a bot: basics, avatar, runtime, skills and plugins, env vars,
 * email, danger rules and sharing. Non-owners get a read-only view.
 */
import {useEffect, useRef, useState} from 'react';
import type {FormEvent, ReactNode} from 'react';
import {Link, useNavigate, useParams} from 'react-router';

import {useAuth} from '../auth';
import {BotSchedules} from '../components/BotSchedules';
import {DangerRulesEditor} from '../components/DangerRules';
import {EnvBindingPicker} from '../components/EnvBindingPicker';
import {HarnessInstallHint} from '../components/HarnessList';
import {BotMemories} from '../components/MemoryPanel';
import {Icon} from '../components/icons';
import {Markdown} from '../components/Markdown';
import {Badge, Button, Card, Loading, Notice, PageHeader, SearchField, Select, TextArea, TextInput, Toggle} from '../components/ui';
import {useApi} from '../hooks';
import {modelOptions} from '../types';
import type {Bot, DangerConfig, EnvVar, Extension, Harness, HarnessAccount} from '../types';
import {BotAvatar} from './BotsPage';

type Extra = NonNullable<DangerConfig['extra']>[number];

interface Form {
  name: string;
  description: string;
  harness: string;
  model: string;
  effort: string;
  /** Shared account id as a string; '' follows the harness default. */
  account_id: string;
  extension_ids: number[];
  env_var_ids: number[];
  env_groups: string[];
  visibility: 'private' | 'public';
  allow_reference: boolean;
  allow_edit: boolean;
  email: string;
  api_key: string;
  smtp_host: string;
  smtp_port: string;
  smtp_user: string;
  smtp_password: string;
  smtp_security: 'starttls' | 'ssl' | 'none';
  disabled: string[];
  extra: Extra[];
}

const EMPTY: Form = {
  name: '',
  description: '',
  harness: 'claude',
  model: '',
  effort: '',
  account_id: '',
  extension_ids: [],
  env_var_ids: [],
  env_groups: [],
  visibility: 'private',
  allow_reference: false,
  allow_edit: false,
  email: '',
  api_key: '',
  smtp_host: '',
  smtp_port: '587',
  smtp_user: '',
  smtp_password: '',
  smtp_security: 'starttls',
  disabled: [],
  extra: [],
};

function toForm(bot: Bot): Form {
  return {
    ...EMPTY,
    name: bot.name,
    description: bot.description,
    harness: bot.harness,
    model: bot.model ?? '',
    effort: bot.effort ?? '',
    account_id: bot.account_id ? String(bot.account_id) : '',
    extension_ids: bot.extensions.map((e) => e.id),
    env_var_ids: bot.env_var_ids ?? [],
    env_groups: bot.env_groups ?? [],
    visibility: bot.visibility,
    allow_reference: bot.allow_reference,
    allow_edit: bot.allow_edit,
    email: bot.email ?? '',
    smtp_host: bot.smtp?.host ?? '',
    smtp_port: String(bot.smtp?.port ?? 587),
    smtp_user: bot.smtp?.user ?? '',
    smtp_security: bot.smtp?.ssl ? 'ssl' : bot.smtp?.starttls === false ? 'none' : 'starttls',
    disabled: bot.danger_config.disabled ?? [],
    extra: bot.danger_config.extra ?? [],
  };
}

/** Builds the API body from the form; secrets are only sent when typed. */
function toBody(form: Form, isNew: boolean, system = false, background = false, shared = false): Record<string, unknown> {
  const danger = {disabled: form.disabled, extra: form.extra.filter((x) => x.pattern.trim())};
  const runtime = {
    harness: form.harness,
    model: form.model,
    effort: form.effort,
    account_id: form.account_id ? Number(form.account_id) : null,
  };
  // Background system bots (the 后台助手) only carry a name and a runtime.
  if (background) return {name: form.name, ...runtime};
  if (shared) {
    // Editing someone else's public bot: the owner keeps credentials, mail, danger rules and sharing.
    return {name: form.name, description: form.description, ...runtime, extension_ids: form.extension_ids};
  }
  if (system) {
    // System bots accept persona, runtime, extensions and danger rules.
    return {
      name: form.name,
      description: form.description,
      harness: form.harness,
      model: form.model,
      effort: form.effort,
      account_id: form.account_id ? Number(form.account_id) : null,
      extension_ids: form.extension_ids,
      danger_config: danger,
    };
  }
  const body: Record<string, unknown> = {
    name: form.name,
    description: form.description,
    harness: form.harness,
    model: form.model,
    effort: form.effort,
    account_id: form.account_id ? Number(form.account_id) : null,
    extension_ids: form.extension_ids,
    env_var_ids: form.env_var_ids,
    env_groups: form.env_groups,
    visibility: form.visibility,
    allow_reference: form.visibility === 'public' && form.allow_reference,
    allow_edit: form.visibility === 'public' && form.allow_edit,
    email: form.email,
    danger_config: danger,
  };
  if (isNew && !form.email) delete body.email;
  if (form.api_key) body.api_key = form.api_key;
  if (form.smtp_host) {
    body.smtp = {
      host: form.smtp_host,
      port: Number(form.smtp_port) || 587,
      user: form.smtp_user || null,
      password: form.smtp_password || null,
      starttls: form.smtp_security === 'starttls',
      ssl: form.smtp_security === 'ssl',
    };
  } else if (!isNew) {
    body.smtp_clear = true;
  }
  return body;
}

function Section({title, hint, children}: {title: string; hint?: ReactNode; children: ReactNode}) {
  return (
    <Card className="p-5">
      <h2 className="font-medium text-slate-900">{title}</h2>
      {hint && <p className="mt-0.5 text-sm text-slate-500">{hint}</p>}
      <div className="mt-4">{children}</div>
    </Card>
  );
}

function ExtensionLabel({ext}: {ext: Pick<Extension, 'kind' | 'name'> & {description?: string}}) {
  return (
    <span className="flex min-w-0 flex-1 items-center gap-2 text-sm">
      <Badge tone={ext.kind === 'plugin' ? 'indigo' : 'slate'}>{ext.kind === 'plugin' ? '插件' : 'Skill'}</Badge>
      <span className="min-w-0 flex-1 truncate">
        <span className="font-medium">{ext.name}</span>
        {ext.description && <span className="text-slate-500"> · {ext.description}</span>}
      </span>
    </span>
  );
}

/** Whether a bot on `harness` can mount `ext`; skills work everywhere. */
export function canMount(ext: Pick<Extension, 'kind' | 'harnesses'>, harness: string): boolean {
  return ext.kind === 'skill' || !ext.harnesses || ext.harnesses.includes(harness);
}

/** The bot's skills and plugins, in one list per kind. */
function ExtensionPicker({
  available,
  mounted,
  selected,
  harness,
  onChange,
}: {
  available: Extension[];
  /** The bot's saved extensions, for names of ones no longer listed. */
  mounted: Bot['extensions'];
  selected: number[];
  harness: string;
  onChange(ids: number[]): void;
}) {
  return (
    <div className="space-y-5">
      {(['skill', 'plugin'] as const).map((kind) => (
        <KindPicker
          key={kind}
          kind={kind}
          available={available.filter((e) => e.kind === kind)}
          mounted={mounted.filter((e) => e.kind === kind)}
          selected={selected}
          harness={harness}
          onChange={onChange}
        />
      ))}
      {available.length === 0 && (
        <p className="text-sm text-slate-500">
          还没有可用的 Skill 或插件，去 <Link className="text-indigo-600 underline" to="/skills">Skill 与插件</Link> 找「Skill 助手」安装。
        </p>
      )}
    </div>
  );
}

/**
 * Enabled skills or plugins of one kind, with an「添加」panel that appends from
 * everything the user can mount. Plugins the bot's harness cannot load are
 * listed but disabled.
 */
function KindPicker({
  kind,
  available,
  mounted,
  selected,
  harness,
  onChange,
}: {
  kind: Extension['kind'];
  available: Extension[];
  mounted: Bot['extensions'];
  selected: number[];
  harness: string;
  onChange(ids: number[]): void;
}) {
  const [adding, setAdding] = useState(false);
  const [query, setQuery] = useState('');
  const label = kind === 'plugin' ? '插件' : 'Skill';
  const byId = new Map<number, Pick<Extension, 'id' | 'kind' | 'name'> & {description?: string}>(mounted.map((e) => [e.id, e]));
  for (const e of available) byId.set(e.id, e);
  const enabled = selected.map((id) => byId.get(id)).filter((e) => e !== undefined && e.kind === kind) as Pick<Extension, 'id' | 'kind' | 'name'>[];
  const q = query.trim().toLowerCase();
  const candidates = available.filter(
    (e) => !selected.includes(e.id) && (!q || `${e.name} ${e.description ?? ''}`.toLowerCase().includes(q)),
  );
  const none = available.every((e) => selected.includes(e.id));

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-sm font-medium text-slate-800">{label}</h3>
        {!adding && (
          <Button size="sm" onClick={() => setAdding(true)} disabled={available.length === 0}>
            <Icon name="plus" size={14} />
            添加{label}
          </Button>
        )}
      </div>
      {enabled.length === 0 ? (
        <p className="text-sm text-slate-500">还没有启用{label}。</p>
      ) : (
        <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200" aria-label={`已启用的${label}`}>
          {enabled.map((e) => (
            <li key={e.id} className="flex items-center gap-2 py-1.5 pr-1.5 pl-3">
              <ExtensionLabel ext={e} />
              <button
                type="button"
                onClick={() => onChange(selected.filter((id) => id !== e.id))}
                aria-label={`移除 ${e.name}`}
                title="移除"
                className="inline-flex size-8 shrink-0 cursor-pointer items-center justify-center rounded-md text-slate-500 hover:bg-slate-100 hover:text-red-600"
              >
                <Icon name="close" size={16} />
              </button>
            </li>
          ))}
        </ul>
      )}

      {adding && (
        <div className="rounded-lg border border-slate-200 bg-slate-50 p-2">
          <div className="flex items-center gap-2">
            <SearchField
              label={`搜索${label}`}
              placeholder="搜索名称或描述"
              autoFocus
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              className="flex-1 bg-white"
            />
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                setAdding(false);
                setQuery('');
              }}
            >
              完成
            </Button>
          </div>
          {candidates.length === 0 ? (
            <p className="px-1 pt-2 text-sm text-slate-500">{none ? '已全部启用。' : '没有匹配的条目。'}</p>
          ) : (
            <ul className="mt-2 max-h-64 divide-y divide-slate-100 overflow-y-auto rounded-md border border-slate-200 bg-white">
              {candidates.map((e) => {
                const ok = canMount(e, harness);
                return (
                  <li key={e.id}>
                    <button
                      type="button"
                      onClick={() => onChange([...selected, e.id])}
                      disabled={!ok}
                      aria-label={`添加 ${e.name}`}
                      title={ok ? undefined : `当前引擎 ${harness} 不能加载这个插件`}
                      className="flex w-full cursor-pointer items-center gap-2 px-3 py-2 text-left hover:bg-slate-50 disabled:cursor-not-allowed disabled:bg-white"
                    >
                      <span className={`flex min-w-0 flex-1 flex-col ${ok ? '' : 'opacity-60'}`}>
                        <ExtensionLabel ext={e} />
                        {!ok && <span className="mt-0.5 text-xs text-slate-600">仅 {e.harnesses?.join(' / ')} 可用</span>}
                      </span>
                      {ok && <Icon name="plus" size={16} className="shrink-0 text-indigo-600" />}
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

/**
 * Avatar upload and AI generation. A generated avatar is only a candidate:
 * it replaces the current one when the user picks「使用这张头像」.
 */
function AvatarEditor({bot, onChange}: {bot: Bot; onChange(b: Bot): void}) {
  const {authed} = useAuth();
  const features = useApi<{ai_avatar: boolean}>('/api/admin/settings/features');
  const fileRef = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState<'upload' | 'generate' | 'apply' | null>(null);
  const [hint, setHint] = useState('');
  const [preview, setPreview] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const base = `/api/bots/${bot.id}/avatar`;

  async function run(kind: 'upload' | 'generate' | 'apply', fn: () => Promise<void>) {
    setBusy(kind);
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  function upload(file: File) {
    const data = new FormData();
    data.append('file', file);
    void run('upload', async () => onChange(await authed<Bot>(base, {body: data})));
  }

  const generate = () =>
    void run('generate', async () => {
      const r = await authed<{preview: string}>(`${base}/generate`, {body: {hint}});
      setPreview(r.preview);
    });

  const apply = () =>
    void run('apply', async () => {
      onChange(await authed<Bot>(`${base}/apply`, {method: 'POST'}));
      setPreview(null);
    });

  function discard() {
    setPreview(null);
    void authed(`${base}/pending`, {method: 'DELETE'}).catch(() => undefined);
  }

  return (
    <div className="mb-4">
      <Notice tone="error">{error}</Notice>
      <div className="flex flex-wrap items-center gap-3">
        <BotAvatar bot={bot} size={96} />
        <input
          ref={fileRef}
          type="file"
          accept="image/png,image/jpeg,image/webp,image/gif"
          className="hidden"
          aria-label="上传头像文件"
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) upload(f);
            e.target.value = '';
          }}
        />
        <Button size="sm" disabled={busy !== null} onClick={() => fileRef.current?.click()}>
          <Icon name="upload" size={14} />
          上传头像
        </Button>
        {features.data?.ai_avatar && (
          <>
            <input
              aria-label="生成提示"
              placeholder="风格提示（可选）"
              value={hint}
              onChange={(e) => setHint(e.target.value)}
              className="min-w-0 flex-1 rounded-lg border border-slate-300 px-2.5 py-1 text-base sm:max-w-48 sm:text-sm"
            />
            <Button size="sm" disabled={busy !== null} onClick={generate}>
              <Icon name="sparkles" size={14} />
              {busy === 'generate' ? '生成中…' : 'AI 生成'}
            </Button>
          </>
        )}
      </div>
      {preview && (
        <div role="group" aria-label="生成的头像预览" className="mt-3 flex flex-wrap items-center gap-4 rounded-xl border border-slate-200 bg-slate-50 p-3">
          <img src={preview} alt="生成的头像预览" width={160} height={160} className="size-40 shrink-0 rounded-full bg-white object-cover" />
          <div className="min-w-0 flex-1">
            <p className="mb-2 text-sm text-slate-700">这是生成的候选头像，确认后才会替换当前头像。</p>
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant="primary" disabled={busy !== null} onClick={apply}>
                {busy === 'apply' ? '应用中…' : '使用这张头像'}
              </Button>
              <Button size="sm" disabled={busy !== null} onClick={generate}>
                {busy === 'generate' ? '生成中…' : '重新生成'}
              </Button>
              <Button size="sm" variant="ghost" disabled={busy !== null} onClick={discard}>
                放弃
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

/** Link back to the bot list tab the bot belongs to. */
function BackToBots({mine}: {mine: boolean}) {
  return (
    <Link to={mine ? '/bots?scope=mine' : '/bots'} className="mb-3 inline-flex cursor-pointer items-center gap-1 text-sm text-slate-500 hover:text-slate-800">
      <Icon name="back" size={14} />
      {mine ? '我的 Bot' : 'Bot 市场'}
    </Link>
  );
}

function ReadOnlyBot({bot}: {bot: Bot}) {
  const {authed} = useAuth();
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  return (
    <section>
      <BackToBots mine={false} />
      <PageHeader
        title={bot.name}
        subtitle={`${bot.system_kind ? '系统内置' : `作者 ${bot.owner_name ?? ''}`} · ${bot.harness}${bot.model ? ` / ${bot.model}` : ''}`}
        actions={
          !bot.system_kind && (
            <Button
              variant="primary"
              onClick={() =>
                authed<Bot>(`/api/bots/${bot.id}/fork`, {method: 'POST'}).then(
                  (c) => navigate(`/bots/${c.id}`),
                  (e: Error) => setError(e.message),
                )
              }
            >
              Fork 到我的
            </Button>
          )
        }
      />
      <Notice tone="error">{error}</Notice>
      <Card className="p-5">
        <div className="mb-3 flex items-center gap-3">
          <BotAvatar bot={bot} size={56} />
          <div className="flex flex-wrap gap-1">
            {bot.extensions.map((e) => (
              <Badge key={e.id} tone={e.kind === 'plugin' ? 'indigo' : 'slate'}>{e.name}</Badge>
            ))}
          </div>
        </div>
        <Markdown>{bot.description || '暂无描述'}</Markdown>
      </Card>
      <div className="mt-4">
        <BotSchedules botId={bot.id} botName={bot.name} />
      </div>
      <div className="mt-4">
        <BotMemories botId={bot.id} botName={bot.name} />
      </div>
    </section>
  );
}

/** Bot editor at `/bots/new` and `/bots/:id`. */
export function BotEditorPage() {
  const {id} = useParams();
  const isNew = id === undefined;
  const {authed} = useAuth();
  const navigate = useNavigate();
  const loaded = useApi<Bot>(isNew ? null : `/api/bots/${id}`);
  const harnesses = useApi<Harness[]>('/api/harnesses');
  const extensions = useApi<Extension[]>('/api/extensions?scope=all');
  const [droppedNote, setDroppedNote] = useState<string | null>(null);

  const envVars = useApi<EnvVar[]>('/api/env-vars');
  const accounts = useApi<HarnessAccount[]>('/api/accounts');
  const [bot, setBot] = useState<Bot | null>(null);
  const [form, setForm] = useState<Form>(EMPTY);
  /** Switches engine and unmounts plugins the new one cannot load. */
  function changeHarness(next: string) {
    const blocked = (extensions.data ?? []).filter((x) => form.extension_ids.includes(x.id) && !canMount(x, next));
    setDroppedNote(blocked.length ? `${next} 不能加载插件 ${blocked.map((x) => x.name).join('、')}，已从这个 Bot 移除。` : null);
    setForm((f) => ({
      ...f,
      harness: next,
      model: '',
      effort: '',
      account_id: '',
      extension_ids: f.extension_ids.filter((id) => !blocked.some((x) => x.id === id)),
    }));
  }
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  /** Harnesses whose credentials live on the 模型 page instead of the bot. */
  const accountHarness = ACCOUNT_HARNESSES.includes(form.harness);
  const clearApiKey = () =>
    bot && authed<Bot>(`/api/bots/${bot.id}`, {method: 'PATCH', body: {api_key: ''}}).then(setBot, (e: Error) => setError(e.message));

  useEffect(() => {
    if (loaded.data) {
      setBot(loaded.data);
      setForm(toForm(loaded.data));
    }
  }, [loaded.data]);

  const set = <K extends keyof Form>(key: K, value: Form[K]) => setForm((f) => ({...f, [key]: value}));

  if (!isNew && !bot) return loaded.error ? <Notice tone="error">{loaded.error}</Notice> : <Loading />;
  if (bot && !bot.can_edit) return <ReadOnlyBot bot={bot} />;
  const system = Boolean(bot?.system_kind);
  const background = bot?.system_kind === 'tool';
  // A public bot another user allows everyone to edit.
  const shared = Boolean(bot && !system && !bot.is_owner);
  // Bots others run may only mount public extensions.
  const publicOnly = system || shared;

  const harness = harnesses.data?.find((h) => h.name === form.harness);
  const {options: effortOptions, tunable: effortTunable} = effortsForModel(harness, form.model);
  const validEffort = harness ? (effortOptions.some((x) => x.id === form.effort) ? form.effort : '') : form.effort;

  function changeModel(nextModel: string) {
    const next = effortsForModel(harness, nextModel);
    setForm((f) => ({
      ...f,
      model: nextModel,
      effort: next.options.some((x) => x.id === f.effort) ? f.effort : '',
    }));
  }

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setSaving(true);
    setError(null);
    setMessage(null);
    try {
      const effectiveForm = harness ? {...form, effort: validEffort} : form;
      const body = toBody(effectiveForm, isNew, system, background, shared);
      const saved = isNew
        ? await authed<Bot>('/api/bots', {body})
        : await authed<Bot>(`/api/bots/${id}`, {method: 'PATCH', body});
      if (isNew) {
        navigate(`/bots/${saved.id}`, {replace: true});
      } else {
        setBot(saved);
        setForm(toForm(saved));
        setMessage('已保存');
      }
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setSaving(false);
    }
  }

  async function remove() {
    if (!bot || !window.confirm(`删除 ${bot.name}？此操作不可撤销。`)) return;
    try {
      await authed(`/api/bots/${bot.id}`, {method: 'DELETE'});
      navigate('/bots?scope=mine', {replace: true});
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function reset() {
    if (!bot || !window.confirm(`把 ${bot.name} 恢复为内置默认？名称、人设、规范和危险规则的修改都会丢失。`)) return;
    try {
      const saved = await authed<Bot>(`/api/bots/${bot.id}/reset`, {method: 'POST'});
      setBot(saved);
      setForm(toForm(saved));
      setMessage('已恢复默认');
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function exportJson() {
    if (!bot) return;
    const data = await authed<unknown>(`/api/bots/${bot.id}/export`);
    const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], {type: 'application/json'}));
    const a = document.createElement('a');
    a.href = url;
    a.download = `${bot.name}.bot.json`;
    a.click();
    URL.revokeObjectURL(url);
  }

  return (
    <section>
      <BackToBots mine={isNew || !!bot?.is_owner} />
      <PageHeader
        title={isNew ? '新建 Bot' : `编辑 ${bot?.name}`}
        subtitle={
          background
            ? '后台助手负责把自然语言转换成定时任务、生成 Skill 草稿等后台任务。它不参与聊天，只需要设置运行方式，修改对所有用户生效。'
            : system
              ? '系统内置 Bot，修改对所有用户生效。'
              : shared
                ? `${bot?.owner_name ?? '作者'} 允许他人编辑这个 Bot。修改对所有使用者生效；API Key、环境变量、邮件、危险规则和分享设置只有作者能改。`
                : undefined
        }
        actions={
          background || shared ? undefined : bot && system ? (
            <Button onClick={() => void reset()}>恢复默认</Button>
          ) : bot && (
            <>
              <Button onClick={() => void exportJson()}>
                <Icon name="download" size={16} />
                导出
              </Button>
              <Button variant="danger" onClick={() => void remove()}>
                删除
              </Button>
            </>
          )
        }
      />
      <Notice tone="error">{error}</Notice>
      <Notice tone="info">{message}</Notice>
      {bot && !background && (
        <div className="mb-4 space-y-4">
          <BotSchedules botId={bot.id} botName={bot.name} />
          <BotMemories botId={bot.id} botName={bot.name} />
        </div>
      )}
      <form onSubmit={onSubmit} className="space-y-4">
        <Section title="基本信息">
          {bot && !background && <AvatarEditor bot={bot} onChange={setBot} />}
          <TextInput label="名称" required maxLength={64} value={form.name} onChange={(e) => set('name', e.target.value)} />
          {!background && (
          <TextArea
            label="人设与职责"
            hint="支持 Markdown，会作为系统提示词的一部分。"
            rows={6}
            value={form.description}
            onChange={(e) => set('description', e.target.value)}
          />
          )}
        </Section>

        <Section title="运行方式" hint="选择用哪个 CLI、哪个账号和哪个模型运行。CLI 的安装和账号在「模型配置」页统一管理。">
          <RuntimeSummary
            harness={harness}
            fallbackName={form.harness}
            account={accountHarness ? pickedAccount(accounts.data ?? [], form.harness, form.account_id) : undefined}
            model={form.model}
            effort={effortOptions.find((x) => x.id === validEffort)?.label}
          />
          <div className={accountHarness ? 'grid gap-x-4 sm:grid-cols-2' : ''}>
          <Select
            label="Harness"
            value={form.harness}
            onChange={(e) => changeHarness(e.target.value)}
            options={(harnesses.data ?? [{name: form.harness, label: form.harness, available: true} as Harness]).map((h) => ({
              value: h.name,
              label: h.available ? `${h.label}${h.version ? ` · ${h.version}` : ''}` : `${h.label}（未安装）`,
              // Missing ones stay selectable when they can be installed right here.
              disabled: !h.available && !h.install_command,
            }))}
          />
          {accountHarness && (
            <AccountSelect
              accounts={(accounts.data ?? []).filter((a) => a.harness === form.harness)}
              value={form.account_id}
              onChange={(v) => set('account_id', v)}
            />
          )}
          </div>
          {harnesses.data && (
            <HarnessInstallHint harnesses={harnesses.data} selected={form.harness} onChanged={harnesses.reload} />
          )}
          <div className="grid gap-x-4 sm:grid-cols-2">
            <Select
              label="模型"
              value={form.model}
              onChange={(e) => changeModel(e.target.value)}
              options={modelOptions(harness?.models ?? [], form.model)}
            />
            <Select
              label="推理强度"
              value={validEffort}
              disabled={!effortTunable}
              onChange={(e) => set('effort', e.target.value)}
              options={
                effortTunable
                  ? [{value: '', label: '默认'}, ...effortOptions.map((m) => ({value: m.id, label: m.label}))]
                  : [{value: '', label: '该模型不支持调节'}]
              }
            />
          </div>
          {accountHarness && <AccountModelNote account={pickedAccount(accounts.data ?? [], form.harness, form.account_id)} model={form.model} />}
          {!system && !shared && !accountHarness && (
            <>
            <TextInput
              label="API Key（可选）"
              type="password"
              autoComplete="off"
              placeholder={bot?.has_api_key ? '已设置（留空保持不变）' : '留空则使用服务器上登录的账号'}
              value={form.api_key}
              onChange={(e) => set('api_key', e.target.value)}
              hint="加密存储，仅在运行时注入环境变量。"
            />
            {bot?.has_api_key && <ClearApiKey onClear={clearApiKey} />}
            </>
          )}
          {!system && !shared && accountHarness && bot?.has_api_key && (
            <div className="mb-4 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
              <p>
                这个 bot 还保存着旧的 API Key，它会优先于上面的运行账号。建议把它添加到{' '}
                <Link to="/models" className="cursor-pointer font-medium underline">模型配置</Link>
                页的共享账号，再清除这里的 Key。
              </p>
              <ClearApiKey onClear={clearApiKey} />
            </div>
          )}
        </Section>

        {!background && (
        <Section
          title="Skill 与插件"
          hint={`Skill 所有引擎都能用；插件由 Claude Code / CodeBuddy 原生加载，其他引擎只能用插件里的 Skill、命令和本地 MCP，只含其他组件的插件不能挂载。${publicOnly ? '他人也会使用这个 Bot，只能挂载公开的条目。' : ''}`}
        >
          {droppedNote && <Notice tone="warning">{droppedNote}</Notice>}
          <ExtensionPicker
            available={(extensions.data ?? []).filter((e) => !publicOnly || e.visibility === 'public')}
            mounted={bot?.extensions ?? []}
            selected={form.extension_ids}
            harness={form.harness}
            onChange={(ids) => set('extension_ids', ids)}
          />
        </Section>
        )}

        {!system && !shared && (
        <Section title="环境变量" hint="运行时注入；敏感变量的值只能通过 get_secret 工具在审批后读取。勾选整组时，之后加入该组的变量也会自动带上。">
          <EnvBindingPicker
            vars={(envVars.data ?? []).filter((v) => v.scope === 'user')}
            ids={form.env_var_ids}
            groups={form.env_groups}
            onChange={({ids, groups}) => setForm((f) => ({...f, env_var_ids: ids, env_groups: groups}))}
            empty={
              <>
                还没有个人环境变量，去 <Link className="text-indigo-600 underline" to="/env">环境变量</Link> 添加。
              </>
            }
          />
        </Section>
        )}

        {!system && !shared && (
        <Section title="邮件" hint="Bot 用于发送邮件的身份。留空 SMTP 则使用实例默认配置。">
          <TextInput label="发件邮箱" type="email" value={form.email} onChange={(e) => set('email', e.target.value)} />
          <div className="grid gap-x-4 sm:grid-cols-[1fr_8rem]">
            <TextInput label="SMTP 主机" value={form.smtp_host} onChange={(e) => set('smtp_host', e.target.value)} />
            <TextInput label="端口" inputMode="numeric" value={form.smtp_port} onChange={(e) => set('smtp_port', e.target.value)} />
          </div>
          <div className="grid gap-x-4 sm:grid-cols-2">
            <TextInput label="用户名" autoComplete="off" value={form.smtp_user} onChange={(e) => set('smtp_user', e.target.value)} />
            <TextInput
              label="密码"
              type="password"
              autoComplete="off"
              placeholder={bot?.smtp?.has_password ? '已设置（留空保持不变）' : ''}
              value={form.smtp_password}
              onChange={(e) => set('smtp_password', e.target.value)}
            />
          </div>
          <Select
            label="加密方式"
            value={form.smtp_security}
            onChange={(e) => set('smtp_security', e.target.value as Form['smtp_security'])}
            options={[
              {value: 'starttls', label: 'STARTTLS'},
              {value: 'ssl', label: 'SSL/TLS'},
              {value: 'none', label: '不加密'},
            ]}
          />
        </Section>
        )}

        {!background && !shared && (
        <Section title="危险操作" hint="命中的操作需要人工审批后才会执行。关闭某条规则即对该 Bot 放行。">
          <DangerRulesEditor
            value={{disabled: form.disabled, extra: form.extra}}
            onChange={(v) => setForm((f) => ({...f, ...v}))}
          />
        </Section>
        )}

        {!system && !shared && (
        <Section title="分享">
          <Toggle
            label="公开到 Bot 市场"
            hint="其他用户可以查看配置并 Fork。API Key、邮箱密码和环境变量不会被复制。"
            checked={form.visibility === 'public'}
            onChange={(on) => set('visibility', on ? 'public' : 'private')}
          />
          {form.visibility === 'public' && (
            <>
              <Toggle
                label="允许他人直接引用"
                hint="他人可以不 Fork、直接把这个 Bot 拉进自己的会话。"
                checked={form.allow_reference}
                onChange={(on) => set('allow_reference', on)}
              />
              {form.allow_reference && (
                <Notice tone="warning">
                  直接引用时，Bot 会以<strong>你的</strong> API Key、环境变量和邮箱身份为他人工作，可能产生费用或泄露凭据。
                </Notice>
              )}
              <Toggle
                label="允许他人编辑"
                hint="其他用户可以修改名称、头像、人设、运行方式和 Skill。API Key、环境变量、邮件、危险规则和分享设置仍只有你能改，也只有你能删除。"
                checked={form.allow_edit}
                onChange={(on) => set('allow_edit', on)}
              />
            </>
          )}
        </Section>
        )}

        <div className="sticky bottom-0 -mx-4 border-t border-slate-200 bg-white/90 px-4 py-3 backdrop-blur">
          <Button type="submit" variant="primary" disabled={saving}>
            {saving ? '保存中…' : isNew ? '创建' : '保存'}
          </Button>
        </div>
      </form>
    </section>
  );
}

const ACCOUNT_HARNESSES = ['claude', 'codex', 'antigravity', 'codebuddy', 'zcode'];

function ClearApiKey({onClear}: {onClear(): void}) {
  return (
    <Button size="sm" variant="danger" className="mt-2" onClick={onClear}>
      清除 API Key
    </Button>
  );
}

/** Picks the shared account a bot runs on; '' follows the harness default. */
function AccountSelect({accounts, value, onChange}: {accounts: HarnessAccount[]; value: string; onChange(v: string): void}) {
  const fallback = accounts.find((a) => a.is_default);
  return (
    <Select
      label="运行账号"
      value={value}
      onChange={(e) => onChange(e.target.value)}
      options={[
        {value: '', label: fallback ? `跟随默认（当前：${fallback.name}）` : '跟随默认（当前：服务器登录的账号）'},
        ...accounts.map((a) => ({value: String(a.id), label: `${a.name} · ${a.kind === 'api_key' ? 'API Key' : '订阅'}`})),
      ]}
      hint={
        <>
          额度用完时换一个即可。账号在 <Link to="/models" className="cursor-pointer text-indigo-700 underline">模型配置</Link> 页由团队共同维护。
        </>
      }
    />
  );
}

/**
 * The account a bot will actually use: the picked one, else the harness default.
 * Undefined means the server's own login.
 */
function pickedAccount(accounts: HarnessAccount[], harness: string, id: string): HarnessAccount | undefined {
  const mine = accounts.filter((a) => a.harness === harness);
  return id ? mine.find((a) => String(a.id) === id) : mine.find((a) => a.is_default);
}

/** One line saying what the bot runs on with the current choices. */
function RuntimeSummary({
  harness,
  fallbackName,
  account,
  model,
  effort,
}: {
  harness: Harness | undefined;
  fallbackName: string;
  account: HarnessAccount | undefined | null;
  model: string;
  effort: string | undefined;
}) {
  const parts = [
    harness?.label ?? fallbackName,
    account === undefined ? '服务器登录' : account?.name,
    model || account?.model || '默认模型',
    effort,
  ].filter(Boolean);
  return (
    <p className="mb-3 flex flex-wrap items-center gap-1.5 rounded-lg bg-slate-50 px-3 py-2 text-sm text-slate-700" aria-label="当前运行方式">
      <Icon name="terminal" size={16} />
      {parts.join(' · ')}
    </p>
  );
}

/** Mentions the model an account pins when the bot leaves its model on default. */
function AccountModelNote({account, model}: {account: HarnessAccount | undefined; model: string}) {
  if (!account?.model || model) return null;
  return <p className="-mt-2 mb-3 text-xs text-slate-500">模型留默认时使用账号「{account.name}」指定的 {account.model}。</p>;
}

/** Reasoning effort choices valid for `model` (falling back to harness-wide efforts). */
export function effortsForModel(
  harness: Harness | undefined,
  model: string,
): {options: {id: string; label: string}[]; tunable: boolean} {
  if (!harness) return {options: [], tunable: true};
  const effective = model || harness.default_model || '';
  const byModel = harness.model_efforts;
  if (byModel && effective && Object.prototype.hasOwnProperty.call(byModel, effective)) {
    const list = byModel[effective] ?? [];
    return {options: list, tunable: list.length > 0};
  }
  return {options: harness.efforts ?? [], tunable: true};
}
