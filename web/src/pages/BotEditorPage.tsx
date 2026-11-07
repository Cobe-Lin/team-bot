/**
 * @fileoverview Create or edit a bot: basics, avatar, runtime, specs, env vars,
 * email, danger rules and sharing. Non-owners get a read-only view.
 */
import {useEffect, useRef, useState} from 'react';
import type {FormEvent, ReactNode} from 'react';
import {Link, useNavigate, useParams} from 'react-router';

import {useAuth} from '../auth';
import {Icon} from '../components/icons';
import {Markdown} from '../components/Markdown';
import {Badge, Button, Card, Loading, Notice, PageHeader, Select, TextArea, TextInput, Toggle} from '../components/ui';
import {useApi} from '../hooks';
import type {Bot, DangerConfig, DangerRule, EnvVar, Harness, Spec} from '../types';
import {BotAvatar} from './BotsPage';

type Extra = NonNullable<DangerConfig['extra']>[number];

interface Form {
  name: string;
  description: string;
  harness: string;
  model: string;
  effort: string;
  spec_ids: number[];
  env_var_ids: number[];
  visibility: 'private' | 'public';
  allow_reference: boolean;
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
  spec_ids: [],
  env_var_ids: [],
  visibility: 'private',
  allow_reference: false,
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
    spec_ids: bot.specs.map((s) => s.id),
    env_var_ids: bot.env_var_ids ?? [],
    visibility: bot.visibility,
    allow_reference: bot.allow_reference,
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
function toBody(form: Form, isNew: boolean): Record<string, unknown> {
  const body: Record<string, unknown> = {
    name: form.name,
    description: form.description,
    harness: form.harness,
    model: form.model,
    effort: form.effort,
    spec_ids: form.spec_ids,
    env_var_ids: form.env_var_ids,
    visibility: form.visibility,
    allow_reference: form.visibility === 'public' && form.allow_reference,
    email: form.email,
    danger_config: {disabled: form.disabled, extra: form.extra.filter((x) => x.pattern.trim())},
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

/** Checkbox list for multi-select of specs or env vars. */
function CheckList<T extends {id: number}>({
  items,
  selected,
  onChange,
  render,
  empty,
}: {
  items: T[];
  selected: number[];
  onChange(ids: number[]): void;
  render(item: T): ReactNode;
  empty: ReactNode;
}) {
  if (items.length === 0) return <p className="text-sm text-slate-500">{empty}</p>;
  return (
    <ul className="max-h-64 divide-y divide-slate-100 overflow-y-auto rounded-lg border border-slate-200">
      {items.map((item) => (
        <li key={item.id}>
          <label className="flex cursor-pointer items-center gap-3 px-3 py-2 hover:bg-slate-50">
            <input
              type="checkbox"
              className="size-4 accent-indigo-600"
              checked={selected.includes(item.id)}
              onChange={(e) =>
                onChange(e.target.checked ? [...selected, item.id] : selected.filter((i) => i !== item.id))
              }
            />
            <span className="min-w-0 flex-1 text-sm">{render(item)}</span>
          </label>
        </li>
      ))}
    </ul>
  );
}

function AvatarEditor({bot, onChange}: {bot: Bot; onChange(b: Bot): void}) {
  const {authed} = useAuth();
  const features = useApi<{ai_avatar: boolean}>('/api/admin/settings/features');
  const fileRef = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [hint, setHint] = useState('');
  const [error, setError] = useState<string | null>(null);

  async function run(fn: () => Promise<Bot>) {
    setBusy(true);
    setError(null);
    try {
      onChange(await fn());
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  function upload(file: File) {
    const data = new FormData();
    data.append('file', file);
    void run(() => authed<Bot>(`/api/bots/${bot.id}/avatar`, {body: data}));
  }

  return (
    <div className="mb-4">
      <Notice tone="error">{error}</Notice>
      <div className="flex flex-wrap items-center gap-3">
        <BotAvatar bot={bot} size={64} />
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
        <Button size="sm" disabled={busy} onClick={() => fileRef.current?.click()}>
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
            <Button
              size="sm"
              disabled={busy}
              onClick={() => void run(() => authed<Bot>(`/api/bots/${bot.id}/avatar/generate`, {body: {hint}}))}
            >
              <Icon name="sparkles" size={14} />
              {busy ? '生成中…' : 'AI 生成'}
            </Button>
          </>
        )}
      </div>
    </div>
  );
}

function ReadOnlyBot({bot}: {bot: Bot}) {
  const {authed} = useAuth();
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  return (
    <section>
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
            {bot.specs.map((s) => (
              <Badge key={s.id}>{s.title}</Badge>
            ))}
          </div>
        </div>
        <Markdown>{bot.description || '暂无描述'}</Markdown>
      </Card>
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
  const specs = useApi<Spec[]>('/api/specs?scope=all');
  const envVars = useApi<EnvVar[]>('/api/env-vars');
  const rules = useApi<DangerRule[]>('/api/bots/danger-rules');
  const [bot, setBot] = useState<Bot | null>(null);
  const [form, setForm] = useState<Form>(EMPTY);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (loaded.data) {
      setBot(loaded.data);
      setForm(toForm(loaded.data));
    }
  }, [loaded.data]);

  const set = <K extends keyof Form>(key: K, value: Form[K]) => setForm((f) => ({...f, [key]: value}));

  if (!isNew && !bot) return loaded.error ? <Notice tone="error">{loaded.error}</Notice> : <Loading />;
  if (bot && !bot.is_owner) return <ReadOnlyBot bot={bot} />;

  const harness = harnesses.data?.find((h) => h.name === form.harness);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setSaving(true);
    setError(null);
    setMessage(null);
    try {
      const body = toBody(form, isNew);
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
      navigate('/bots');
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
      <Link to="/bots" className="mb-3 inline-flex items-center gap-1 text-sm text-slate-500 hover:text-slate-800">
        <Icon name="back" size={14} />
        Bot 市场
      </Link>
      <PageHeader
        title={isNew ? '新建 Bot' : `编辑 ${bot?.name}`}
        actions={
          bot && (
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
      <form onSubmit={onSubmit} className="space-y-4">
        <Section title="基本信息">
          {bot && <AvatarEditor bot={bot} onChange={setBot} />}
          <TextInput label="名称" required maxLength={64} value={form.name} onChange={(e) => set('name', e.target.value)} />
          <TextArea
            label="人设与职责"
            hint="支持 Markdown，会作为系统提示词的一部分。"
            rows={6}
            value={form.description}
            onChange={(e) => set('description', e.target.value)}
          />
        </Section>

        <Section title="运行时" hint="Bot 通过服务器上已安装并登录的 CLI 运行。">
          <Select
            label="Harness"
            value={form.harness}
            onChange={(e) => setForm((f) => ({...f, harness: e.target.value, model: '', effort: ''}))}
            options={(harnesses.data ?? [{name: form.harness, label: form.harness, available: true} as Harness]).map((h) => ({
              value: h.name,
              label: h.available ? `${h.label}${h.version ? ` · ${h.version}` : ''}` : `${h.label}（未安装）`,
              disabled: !h.available,
            }))}
          />
          <div className="grid gap-x-4 sm:grid-cols-2">
            <Select
              label="模型"
              value={form.model}
              onChange={(e) => set('model', e.target.value)}
              options={[{value: '', label: '默认'}, ...(harness?.models ?? []).map((m) => ({value: m.id, label: m.label}))]}
            />
            <Select
              label="推理强度"
              value={form.effort}
              onChange={(e) => set('effort', e.target.value)}
              options={[{value: '', label: '默认'}, ...(harness?.efforts ?? []).map((m) => ({value: m.id, label: m.label}))]}
            />
          </div>
          <TextInput
            label="API Key（可选）"
            type="password"
            autoComplete="off"
            placeholder={bot?.has_api_key ? '已设置（留空保持不变）' : '使用 CLI 自身的登录'}
            value={form.api_key}
            onChange={(e) => set('api_key', e.target.value)}
            hint="加密存储，仅在运行时注入环境变量。"
          />
          {bot?.has_api_key && (
            <Button
              size="sm"
              variant="danger"
              onClick={() =>
                authed<Bot>(`/api/bots/${bot.id}`, {method: 'PATCH', body: {api_key: ''}}).then(setBot, (e: Error) => setError(e.message))
              }
            >
              清除 API Key
            </Button>
          )}
        </Section>

        <Section title="规范" hint="挂载的规范按顺序注入系统提示词。">
          <CheckList
            items={specs.data ?? []}
            selected={form.spec_ids}
            onChange={(ids) => set('spec_ids', ids)}
            empty={
              <>
                还没有可用的规范，去 <Link className="text-indigo-600 underline" to="/specs">规范市场</Link> 看看。
              </>
            }
            render={(s) => (
              <>
                <span className="font-medium">{s.title}</span> <span className="text-slate-500">· {s.category}</span>
              </>
            )}
          />
        </Section>

        <Section title="环境变量" hint="运行时注入；敏感变量的值只能通过 get_secret 工具在审批后读取。">
          <CheckList
            items={(envVars.data ?? []).filter((v) => v.scope === 'user')}
            selected={form.env_var_ids}
            onChange={(ids) => set('env_var_ids', ids)}
            empty={
              <>
                还没有个人环境变量，去 <Link className="text-indigo-600 underline" to="/env">环境变量</Link> 添加。
              </>
            }
            render={(v) => (
              <>
                <code className="font-medium">{v.name}</code> {v.sensitive && <Badge tone="amber">敏感</Badge>}
              </>
            )}
          />
        </Section>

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

        <Section title="危险操作" hint="命中的操作需要人工审批后才会执行。关闭某条规则即对该 Bot 放行。">
          <ul className="mb-4 grid gap-x-6 sm:grid-cols-2">
            {(rules.data ?? []).map((r) => (
              <li key={r.id}>
                <Toggle
                  label={r.label}
                  hint={r.description}
                  checked={!form.disabled.includes(r.id)}
                  onChange={(on) => set('disabled', on ? form.disabled.filter((x) => x !== r.id) : [...form.disabled, r.id])}
                />
              </li>
            ))}
          </ul>
          <p className="mb-2 text-sm font-medium text-slate-700">自定义规则</p>
          <ul className="space-y-2">
            {form.extra.map((x, i) => (
              <li key={i} className="flex flex-wrap gap-2">
                <input
                  aria-label="规则名称"
                  placeholder="名称"
                  value={x.label}
                  onChange={(e) => set('extra', form.extra.map((y, j) => (j === i ? {...y, label: e.target.value} : y)))}
                  className="w-28 rounded-lg border border-slate-300 px-2.5 py-1.5 text-base sm:text-sm"
                />
                <select
                  aria-label="规则类型"
                  value={x.kind}
                  onChange={(e) =>
                    set('extra', form.extra.map((y, j) => (j === i ? {...y, kind: e.target.value as Extra['kind']} : y)))
                  }
                  className="rounded-lg border border-slate-300 px-2 py-1.5 text-base sm:text-sm"
                >
                  <option value="shell">命令（正则）</option>
                  <option value="path">路径（glob）</option>
                  <option value="mcp">MCP 工具名</option>
                </select>
                <input
                  aria-label="匹配模式"
                  placeholder="例如 kubectl\s+delete"
                  value={x.pattern}
                  onChange={(e) => set('extra', form.extra.map((y, j) => (j === i ? {...y, pattern: e.target.value} : y)))}
                  className="min-w-0 flex-1 rounded-lg border border-slate-300 px-2.5 py-1.5 font-mono text-base sm:text-sm"
                />
                <Button size="sm" variant="ghost" aria-label="删除规则" onClick={() => set('extra', form.extra.filter((_, j) => j !== i))}>
                  <Icon name="close" size={14} />
                </Button>
              </li>
            ))}
          </ul>
          <Button size="sm" className="mt-2" onClick={() => set('extra', [...form.extra, {label: '', kind: 'shell', pattern: ''}])}>
            <Icon name="plus" size={14} />
            添加规则
          </Button>
        </Section>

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
            </>
          )}
        </Section>

        <div className="sticky bottom-0 -mx-4 border-t border-slate-200 bg-white/90 px-4 py-3 backdrop-blur">
          <Button type="submit" variant="primary" disabled={saving}>
            {saving ? '保存中…' : isNew ? '创建' : '保存'}
          </Button>
        </div>
      </form>
    </section>
  );
}
