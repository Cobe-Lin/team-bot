/**
 * @fileoverview Shared Claude Code / Codex accounts. Colleagues add their own
 * subscription or API key here so bots can switch to another account when one
 * runs out of quota. Secrets are write-only.
 */
import {useEffect, useState} from 'react';
import type {FormEvent} from 'react';

import {useAuth} from '../auth';
import {Badge, Button, Card, EmptyState, Loading, Modal, Notice, PageHeader, Select, TextArea, TextInput, Toggle} from '../components/ui';
import {Icon} from '../components/icons';
import {useApi} from '../hooks';
import type {AccountLogin, HarnessAccount} from '../types';

const HARNESS_LABEL: Record<HarnessAccount['harness'], string> = {claude: 'Claude Code', codex: 'Codex'};
const KIND_LABEL: Record<HarnessAccount['kind'], string> = {subscription: '订阅账号', api_key: 'API Key'};

/** What the secret field holds for each harness and kind. */
function secretHelp(harness: HarnessAccount['harness'], kind: HarnessAccount['kind']) {
  if (harness === 'claude' && kind === 'subscription') {
    return {label: '长期 Token', hint: '在自己电脑运行 claude setup-token，按提示登录后把生成的 token（sk-ant-oat01-…）粘贴到这里'};
  }
  if (harness === 'claude') {
    return {label: 'API Key', hint: 'Anthropic API Key；用中转站时同时填写下方的中转地址'};
  }
  if (kind === 'subscription') {
    return {
      label: 'auth.json（可选）',
      hint: '可以留空，保存后点「登录」用设备码登录；也可以粘贴已登录电脑上 ~/.codex/auth.json 的全部内容',
    };
  }
  return {label: 'API Key', hint: 'OpenAI API Key（sk-…），保存时会在服务器上执行 codex login'};
}

function statusBadge(a: HarnessAccount) {
  if (a.harness === 'codex' && !a.logged_in) return <Badge tone="amber">未登录</Badge>;
  if (a.status === 'ok') return <Badge tone="emerald">可用</Badge>;
  if (a.status === 'error') return <Badge tone="red">异常</Badge>;
  return <Badge>未检测</Badge>;
}

/** Lists the shared accounts grouped by harness. */
export function AccountsPage() {
  const {authed} = useAuth();
  const accounts = useApi<HarnessAccount[]>('/api/accounts');
  const [editing, setEditing] = useState<Partial<HarnessAccount> | null>(null);
  const [login, setLogin] = useState<HarnessAccount | null>(null);
  const [busy, setBusy] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function run(a: HarnessAccount, fn: () => Promise<unknown>) {
    setBusy(a.id);
    setError(null);
    try {
      await fn();
      accounts.reload();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  const remove = (a: HarnessAccount) => {
    const using = a.bot_count ? `，${a.bot_count} 个 bot 会改用默认账号` : '';
    if (!confirm(`删除账号「${a.name}」${using}？`)) return;
    void run(a, () => authed(`/api/accounts/${a.id}`, {method: 'DELETE'}));
  };

  return (
    <section>
      <PageHeader
        title="Harness 账号"
        subtitle="团队共同维护的 Claude Code / Codex 账号。某个账号额度用完时，把另一个设为默认，或在 bot 设置里单独指定。"
        actions={<Button variant="primary" onClick={() => setEditing({})}>添加账号</Button>}
      />
      <Notice tone="info">
        bot 运行时的账号优先级：bot 自己的 API Key → bot 指定的账号 → 该 Harness 的默认账号 → 服务器上登录的账号。
      </Notice>
      <Notice tone="error">{error ?? accounts.error}</Notice>
      {accounts.data === undefined ? (
        <Loading />
      ) : accounts.data.length === 0 ? (
        <EmptyState title="还没有共享账号">目前所有 bot 都用服务器上登录的账号。添加同事的账号后，可以随时切换。</EmptyState>
      ) : (
        (['claude', 'codex'] as const).map((harness) => {
          const rows = accounts.data!.filter((a) => a.harness === harness);
          if (rows.length === 0) return null;
          return (
            <div key={harness} className="mb-6">
              <h2 className="mb-2 text-sm font-semibold text-slate-700">{HARNESS_LABEL[harness]}</h2>
              <Card>
                <ul className="divide-y divide-slate-100">
                  {rows.map((a) => (
                    <AccountRow
                      key={a.id}
                      account={a}
                      busy={busy === a.id}
                      onEdit={() => setEditing(a)}
                      onDelete={() => remove(a)}
                      onLogin={() => setLogin(a)}
                      onDefault={() =>
                        run(a, () => authed(`/api/accounts/${a.id}/default`, {body: {on: !a.is_default}}))
                      }
                      onTest={() => run(a, () => authed(`/api/accounts/${a.id}/test`, {method: 'POST'}))}
                    />
                  ))}
                </ul>
              </Card>
            </div>
          );
        })
      )}
      {editing && (
        <AccountEditor
          initial={editing}
          onClose={() => setEditing(null)}
          onSaved={(saved) => {
            setEditing(null);
            accounts.reload();
            if (saved.harness === 'codex' && saved.kind === 'subscription' && !saved.logged_in) setLogin(saved);
          }}
        />
      )}
      {login && (
        <LoginDialog
          account={login}
          onClose={() => {
            setLogin(null);
            accounts.reload();
          }}
        />
      )}
    </section>
  );
}

function AccountRow({
  account: a,
  busy,
  onEdit,
  onDelete,
  onLogin,
  onDefault,
  onTest,
}: {
  account: HarnessAccount;
  busy: boolean;
  onEdit(): void;
  onDelete(): void;
  onLogin(): void;
  onDefault(): void;
  onTest(): void;
}) {
  const details = [
    a.masked_secret && <span key="s" className="font-mono">{a.masked_secret}</span>,
    a.base_url && <span key="u" className="break-all font-mono">{a.base_url}</span>,
    a.model && <span key="m">模型 {a.model}</span>,
    a.bot_count > 0 && <span key="b">{a.bot_count} 个 bot 指定使用</span>,
  ].filter(Boolean);
  const by = [a.created_by_name && `${a.created_by_name} 添加`, a.updated_by_name && a.updated_by_name !== a.created_by_name && `${a.updated_by_name} 最后修改`]
    .filter(Boolean)
    .join(' · ');
  return (
    <li className="px-4 py-3">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="font-medium text-slate-900">{a.name}</span>
        {a.is_default && <Badge tone="indigo">默认</Badge>}
        <Badge>{KIND_LABEL[a.kind]}</Badge>
        {statusBadge(a)}
      </div>
      {details.length > 0 && <div className="mt-1 flex flex-wrap gap-x-3 text-xs text-slate-500">{details}</div>}
      {a.note && <p className="mt-1 text-sm text-slate-600">{a.note}</p>}
      {a.status === 'error' && a.status_detail && (
        <p className="mt-1 line-clamp-3 break-all font-mono text-xs text-red-700">{a.status_detail}</p>
      )}
      <div className="mt-2 flex flex-wrap items-center gap-1">
        <Button size="sm" variant={a.is_default ? 'ghost' : 'secondary'} disabled={busy} onClick={onDefault}>
          {a.is_default ? '取消默认' : '设为默认'}
        </Button>
        {a.harness === 'codex' && a.kind === 'subscription' && (
          <Button size="sm" variant="ghost" disabled={busy} onClick={onLogin}>
            {a.logged_in ? '重新登录' : '登录'}
          </Button>
        )}
        <Button size="sm" variant="ghost" disabled={busy} onClick={onTest}>
          {busy ? '处理中…' : '检测'}
        </Button>
        <Button size="sm" variant="ghost" disabled={busy} onClick={onEdit}>编辑</Button>
        {a.can_delete && (
          <Button size="sm" variant="ghost" disabled={busy} onClick={onDelete}>删除</Button>
        )}
        {by && <span className="ml-auto text-xs text-slate-500">{by}</span>}
      </div>
    </li>
  );
}

/** Create or update form; the stored secret is never shown. */
function AccountEditor({
  initial,
  onClose,
  onSaved,
}: {
  initial: Partial<HarnessAccount>;
  onClose(): void;
  onSaved(a: HarnessAccount): void;
}) {
  const {authed} = useAuth();
  const isNew = initial.id === undefined;
  const [harness, setHarness] = useState<HarnessAccount['harness']>(initial.harness ?? 'claude');
  const [kind, setKind] = useState<HarnessAccount['kind']>(initial.kind ?? 'subscription');
  const [name, setName] = useState(initial.name ?? '');
  const [secret, setSecret] = useState('');
  const [baseUrl, setBaseUrl] = useState(initial.base_url ?? '');
  const [model, setModel] = useState(initial.model ?? '');
  const [note, setNote] = useState(initial.note ?? '');
  const [isDefault, setIsDefault] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const help = secretHelp(harness, kind);
  const pasteAuth = harness === 'codex' && kind === 'subscription';
  const relay = harness === 'claude' && kind === 'api_key';
  const secretRequired = isNew && !pasteAuth;

  async function submit(e: FormEvent) {
    e.preventDefault();
    setSaving(true);
    setError(null);
    const extra = {
      ...(secret.trim() ? {secret: secret.trim()} : {}),
      ...(relay ? {base_url: baseUrl.trim() || null} : {}),
      ...(harness === 'claude' ? {model: model.trim() || null} : {}),
    };
    try {
      const saved = isNew
        ? await authed<HarnessAccount>('/api/accounts', {body: {harness, kind, name, note, is_default: isDefault, ...extra}})
        : await authed<HarnessAccount>(`/api/accounts/${initial.id}`, {method: 'PATCH', body: {name, note, ...extra}});
      onSaved(saved);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal open title={isNew ? '添加账号' : `编辑 ${initial.name}`} onClose={onClose}>
      <form onSubmit={submit}>
        <Notice tone="error">{error}</Notice>
        {isNew && (
          <div className="grid gap-x-3 sm:grid-cols-2">
            <Select
              label="Harness"
              value={harness}
              onChange={(e) => setHarness(e.target.value as HarnessAccount['harness'])}
              options={[
                {value: 'claude', label: 'Claude Code'},
                {value: 'codex', label: 'Codex'},
              ]}
            />
            <Select
              label="类型"
              value={kind}
              onChange={(e) => setKind(e.target.value as HarnessAccount['kind'])}
              options={[
                {value: 'subscription', label: harness === 'claude' ? '订阅账号（Pro / Max）' : '订阅账号（ChatGPT）'},
                {value: 'api_key', label: 'API Key'},
              ]}
            />
          </div>
        )}
        <TextInput
          label="名称"
          required
          maxLength={64}
          placeholder="例如：小王的 Max"
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
        {pasteAuth ? (
          <TextArea
            label={help.label}
            rows={4}
            spellCheck={false}
            placeholder={isNew ? '{"tokens": {…}}' : '留空则保持当前登录'}
            value={secret}
            onChange={(e) => setSecret(e.target.value)}
            hint={help.hint}
          />
        ) : (
          <TextInput
            label={help.label}
            type="password"
            autoComplete="off"
            required={secretRequired}
            placeholder={isNew ? '' : '留空则保持不变'}
            value={secret}
            onChange={(e) => setSecret(e.target.value)}
            hint={help.hint}
          />
        )}
        {relay && (
          <TextInput
            label="中转地址（可选）"
            type="url"
            placeholder="https://api.example.com"
            value={baseUrl}
            onChange={(e) => setBaseUrl(e.target.value)}
            hint="填写后以 ANTHROPIC_BASE_URL + ANTHROPIC_AUTH_TOKEN 方式使用"
          />
        )}
        {harness === 'claude' && (
          <TextInput
            label="默认模型（可选）"
            placeholder="留空则用 bot 自己选的模型"
            maxLength={64}
            value={model}
            onChange={(e) => setModel(e.target.value)}
          />
        )}
        <TextInput label="备注" maxLength={500} placeholder="例如：每周一重置额度" value={note} onChange={(e) => setNote(e.target.value)} />
        {isNew && (
          <Toggle label="设为默认" hint={`没有单独指定账号的 ${HARNESS_LABEL[harness]} bot 都会用它`} checked={isDefault} onChange={setIsDefault} />
        )}
        <div className="flex justify-end gap-2">
          <Button onClick={onClose}>取消</Button>
          <Button type="submit" variant="primary" disabled={saving}>{saving ? '保存中…' : '保存'}</Button>
        </div>
      </form>
    </Modal>
  );
}

/** Runs `codex login --device-auth` on the server and shows the code to enter. */
function LoginDialog({account, onClose}: {account: HarnessAccount; onClose(): void}) {
  const {authed} = useAuth();
  const [job, setJob] = useState<AccountLogin | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const path = `/api/accounts/${account.id}/login`;

  useEffect(() => {
    let alive = true;
    authed<AccountLogin>(path, {method: 'POST'})
      .then((j) => alive && setJob(j))
      .catch((e: Error) => alive && setError(e.message));
    return () => {
      alive = false;
    };
  }, [authed, path]);

  const running = job?.status === 'running';
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => {
      authed<AccountLogin>(path)
        .then(setJob)
        .catch((e: Error) => setError(e.message));
    }, 2000);
    return () => clearInterval(timer);
  }, [authed, path, running]);

  async function cancel() {
    if (running) await authed(path, {method: 'DELETE'}).catch(() => undefined);
    onClose();
  }

  async function copy(code: string) {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  }

  return (
    <Modal open title={`登录 Codex：${account.name}`} onClose={cancel}>
      <Notice tone="error">{error}</Notice>
      {!job && !error && <Loading />}
      {job?.status === 'running' && (
        <div className="space-y-4">
          <p className="text-sm text-slate-700">
            请账号主人在自己的浏览器打开下面的链接，登录 ChatGPT 后输入登录码。完成后这里会自动更新，15 分钟内有效。
          </p>
          {job.url && (
            <a
              href={job.url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex cursor-pointer items-center gap-1 break-all text-sm font-medium text-indigo-700 hover:underline"
            >
              {job.url}
              <Icon name="external" size={14} />
            </a>
          )}
          {job.code && (
            <div className="flex flex-wrap items-center gap-3">
              <code className="rounded-lg bg-slate-100 px-4 py-2 font-mono text-2xl font-semibold tracking-widest text-slate-900">{job.code}</code>
              <Button size="sm" onClick={() => copy(job.code!)}>
                <Icon name={copied ? 'check' : 'copy'} size={14} />
                {copied ? '已复制' : '复制'}
              </Button>
            </div>
          )}
          <p className="text-xs text-slate-500">等待登录中…</p>
        </div>
      )}
      {job?.status === 'done' && <Notice tone="info">登录成功，可以点「检测」确认额度是否可用。</Notice>}
      {job?.status === 'failed' && <Notice tone="error">{job.message || '登录失败'}</Notice>}
      <div className="mt-4 flex justify-end">
        <Button variant={running ? 'secondary' : 'primary'} onClick={cancel}>{running ? '取消登录' : '完成'}</Button>
      </div>
    </Modal>
  );
}
