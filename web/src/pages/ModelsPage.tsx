/**
 * @fileoverview The 模型 page: harness CLIs (install, version) together with
 * the shared accounts for Claude Code, Codex, CodeBuddy and ZCode, and each
 * CLI's own server login as the fallback. Colleagues add their own
 * subscription or API key here so bots can switch to another account when one
 * runs out of quota. Secrets are write-only.
 */
import {useEffect, useState} from 'react';
import type {FormEvent} from 'react';
import {useLocation} from 'react-router';

import {useAuth} from '../auth';
import {HarnessStatus} from '../components/HarnessList';
import {Badge, Button, Card, Loading, Modal, Notice, PageHeader, Select, TextArea, TextInput, Toggle} from '../components/ui';
import {Icon} from '../components/icons';
import {copyText} from '../clipboard';
import {useApi} from '../hooks';
import type {AccountLogin, Harness, HarnessAccount, ServerLogin} from '../types';

type AccountHarness = HarnessAccount['harness'];
type Kind = HarnessAccount['kind'];

const HARNESSES: AccountHarness[] = ['claude', 'codex', 'antigravity', 'codebuddy', 'zcode'];
const HARNESS_LABEL: Record<AccountHarness, string> = {
  claude: 'Claude Code',
  codex: 'Codex',
  antigravity: 'Antigravity',
  codebuddy: 'CodeBuddy（WorkBuddy）',
  zcode: 'ZCode',
};
const KIND_LABEL: Record<Kind, string> = {subscription: '订阅账号', api_key: 'API Key'};

/** Account types each harness supports, with the label shown in the picker. */
const KINDS: Record<AccountHarness, {value: Kind; label: string}[]> = {
  claude: [
    {value: 'subscription', label: '订阅账号（Pro / Max）'},
    {value: 'api_key', label: 'API Key'},
  ],
  codex: [
    {value: 'subscription', label: '订阅账号（ChatGPT）'},
    {value: 'api_key', label: 'API Key'},
  ],
  antigravity: [{value: 'subscription', label: '订阅账号（Google 登录）'}],
  // The CodeBuddy login is tied to the server user's home, so a per-account
  // subscription can't be isolated; the server login is the fallback instead.
  codebuddy: [{value: 'api_key', label: 'API Key'}],
  zcode: [
    {value: 'subscription', label: '订阅账号（网页登录）'},
    {value: 'api_key', label: 'Coding Plan API Key'},
  ],
};

/** CodeBuddy edition / ZCode platform choices; harnesses without one are absent. */
const REGIONS: Partial<Record<AccountHarness, {label: string; options: {value: string; label: string}[]}>> = {
  codebuddy: {
    label: '版本',
    options: [
      {value: '', label: '海外版（codebuddy.ai）'},
      {value: 'internal', label: '中国版（codebuddy.cn）'},
      {value: 'ioa', label: 'iOA 版'},
    ],
  },
  zcode: {
    label: '平台',
    options: [
      {value: 'zai', label: 'Z.ai 国际版'},
      {value: 'bigmodel', label: '智谱 BigModel 国内版'},
    ],
  },
};

function regionLabel(a: HarnessAccount) {
  const r = REGIONS[a.harness];
  return r?.options.find((o) => o.value === (a.region ?? ''))?.label ?? null;
}

/** Harnesses whose subscription accounts log in from this page. */
const canLogin = (a: Pick<HarnessAccount, 'harness' | 'kind'>) =>
  a.kind === 'subscription' && (a.harness === 'codex' || a.harness === 'zcode' || a.harness === 'antigravity');

/** What the secret field holds for each harness and kind. */
function secretHelp(harness: AccountHarness, kind: Kind) {
  if (harness === 'codebuddy') {
    return {label: 'API Key', hint: '在 CodeBuddy 控制台创建的 API Key（作为 CODEBUDDY_API_KEY 使用）'};
  }
  if (harness === 'zcode') {
    return {label: 'API Key', hint: '智谱 / Z.ai Coding Plan 的 API Key，只在服务器上用于这个账号'};
  }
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
  if (!a.logged_in) return <Badge tone="amber">未登录</Badge>;
  if (a.status === 'ok') return <Badge tone="emerald">可用</Badge>;
  if (a.status === 'error') return <Badge tone="red">异常</Badge>;
  return <Badge>未检测</Badge>;
}

/** Card order: account harnesses first, then any other CLI the server knows. */
function harnessOrder(harnesses: Harness[] | undefined): string[] {
  const others = (harnesses ?? []).map((h) => h.name).filter((n) => !isAccountHarness(n));
  return [...HARNESSES, ...others];
}

const isAccountHarness = (name: string): name is AccountHarness => (HARNESSES as string[]).includes(name);

/**
 * One page for everything a bot runs on: each harness's CLI install and
 * version, the team's shared accounts for it, and the server's own login
 * used as the last fallback.
 */
export function ModelsPage() {
  const {authed} = useAuth();
  const accounts = useApi<HarnessAccount[]>('/api/accounts');
  const harnesses = useApi<Harness[]>('/api/harnesses');
  const servers = useApi<ServerLogin[]>('/api/accounts/server');
  const [editing, setEditing] = useState<Partial<HarnessAccount> | null>(null);
  const [login, setLogin] = useState<HarnessAccount | null>(null);
  const [busy, setBusy] = useState<number | string | null>(null);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const {hash} = useLocation();
  const loaded = Boolean(harnesses.data && accounts.data);

  useEffect(() => {
    if (loaded && hash) document.getElementById(`harness-${hash.slice(1)}`)?.scrollIntoView({block: 'start'});
  }, [loaded, hash]);

  const reloadAll = () => {
    accounts.reload();
    harnesses.reload();
  };

  async function run(key: number | string, fn: () => Promise<unknown>, after: () => void = reloadAll) {
    setBusy(key);
    setError(null);
    try {
      await fn();
      after();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  /** Probes every CLI again, e.g. after installing or logging in from a terminal. */
  async function recheck() {
    setChecking(true);
    try {
      harnesses.setData(await authed<Harness[]>('/api/harnesses?refresh=true'));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setChecking(false);
    }
  }

  const remove = (a: HarnessAccount) => {
    const using = a.bot_count ? `，${a.bot_count} 个 bot 会改用默认账号` : '';
    if (!confirm(`删除账号「${a.name}」${using}？`)) return;
    void run(a.id, () => authed(`/api/accounts/${a.id}`, {method: 'DELETE'}));
  };

  return (
    <section>
      <PageHeader
        title="模型配置"
        subtitle="Bot 通过服务器上的 Claude Code、Codex、Antigravity、CodeBuddy、ZCode 等 CLI 运行。这里管理 CLI 的安装，以及团队共同维护的订阅账号和 API Key；某个账号额度用完时，把另一个设为默认，或在 bot 设置里单独指定。"
        actions={
          <Button disabled={checking} onClick={() => void recheck()}>
            <Icon name="check" size={16} />
            {checking ? '检测中…' : '重新检测'}
          </Button>
        }
      />
      <Notice tone="info">bot 运行时的账号优先级：bot 指定的账号 → 该 Harness 的默认账号 → 服务器登录（兜底）。</Notice>
      <Notice tone="error">{error ?? accounts.error ?? harnesses.error}</Notice>
      {accounts.data === undefined && harnesses.data === undefined ? (
        <Loading />
      ) : (
        harnessOrder(harnesses.data).map((name) => {
          const h = harnesses.data?.find((x) => x.name === name);
          const account = isAccountHarness(name);
          const label = account ? HARNESS_LABEL[name] : (h?.label ?? name);
          const rows = (accounts.data ?? []).filter((a) => a.harness === name);
          return (
            <div key={name} id={`harness-${name}`} className="mb-4 scroll-mt-10">
              <Card className="p-4 sm:p-5">
                {h ? (
                  <HarnessStatus
                    harness={h}
                    onChanged={harnesses.reload}
                    title={<span className="text-base font-semibold">{label}</span>}
                    loginHint={account ? '在下方添加订阅账号或 API Key，或在服务器上登录作为兜底' : undefined}
                  />
                ) : (
                  <p className="text-base font-semibold text-slate-900">{label}</p>
                )}
                {account && (
                  <>
                    <div className="mt-4 flex items-center justify-between gap-2">
                      <h3 className="text-sm font-medium text-slate-700">共享账号</h3>
                      <Button size="sm" aria-label={`添加 ${label} 账号`} onClick={() => setEditing({harness: name})}>
                        <Icon name="plus" size={16} />
                        添加账号
                      </Button>
                    </div>
                    {rows.length > 0 ? (
                      <ul className="mt-2 divide-y divide-slate-100 rounded-xl border border-slate-200">
                        {rows.map((a) => (
                          <AccountRow
                            key={a.id}
                            account={a}
                            busy={busy === a.id}
                            onEdit={() => setEditing(a)}
                            onDelete={() => remove(a)}
                            onLogin={() => setLogin(a)}
                            onDefault={() =>
                              run(a.id, () => authed(`/api/accounts/${a.id}/default`, {body: {on: !a.is_default}}))
                            }
                            onTest={() => run(a.id, () => authed(`/api/accounts/${a.id}/test`, {method: 'POST'}))}
                          />
                        ))}
                      </ul>
                    ) : (
                      <p className="mt-2 text-sm text-slate-500">还没有共享账号，这个 Harness 的 bot 都用服务器登录。</p>
                    )}
                    <ServerLoginRow
                      login={servers.data?.find((x) => x.harness === name)}
                      hasDefault={rows.some((a) => a.is_default)}
                      busy={busy === name}
                      onTest={() =>
                        run(
                          name,
                          async () => {
                            const out = await authed<ServerLogin>(`/api/accounts/server/${name}/test`, {method: 'POST'});
                            servers.setData([...(servers.data ?? []).filter((x) => x.harness !== name), out]);
                          },
                          () => undefined,
                        )
                      }
                    />
                  </>
                )}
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
            reloadAll();
            if (canLogin(saved) && !saved.logged_in) setLogin(saved);
          }}
        />
      )}
      {login && (
        <LoginDialog
          account={login}
          onClose={() => {
            setLogin(null);
            reloadAll();
          }}
        />
      )}
    </section>
  );
}

/** The CLI's own login on the server, used when no account applies. */
function ServerLoginRow({
  login,
  hasDefault,
  busy,
  onTest,
}: {
  login: ServerLogin | undefined;
  hasDefault: boolean;
  busy: boolean;
  onTest(): void;
}) {
  const status = login?.status ?? 'unknown';
  return (
    <div className="mt-3 rounded-xl bg-slate-50 px-3 py-2">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="text-sm font-medium text-slate-700">服务器登录（兜底）</span>
        {status === 'ok' ? (
          <Badge tone="emerald">可用</Badge>
        ) : status === 'failed' ? (
          <Badge tone="red">异常</Badge>
        ) : (
          <Badge>未检测</Badge>
        )}
        <span className="text-xs text-slate-600">
          {hasDefault ? '已有默认账号，只有它不可用时才需要' : '没有默认账号，未指定账号的 bot 用它'}
        </span>
        <Button size="sm" variant="ghost" className="ml-auto" disabled={busy} onClick={onTest}>
          {busy ? '检测中…' : '检测'}
        </Button>
      </div>
      {status === 'failed' && login?.detail && (
        <p className="mt-1 line-clamp-3 break-all font-mono text-xs text-red-700">{login.detail}</p>
      )}
    </div>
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
    regionLabel(a) && <span key="r">{regionLabel(a)}</span>,
    a.base_url && <span key="u" className="break-all font-mono">{a.base_url}</span>,
    a.model && <span key="m">模型 {a.model}</span>,
    a.bot_count > 0 && <span key="b">{a.bot_count} 个 bot 指定使用</span>,
  ].filter(Boolean);
  const by = [a.created_by_name && `${a.created_by_name} 添加`, a.updated_by_name && a.updated_by_name !== a.created_by_name && `${a.updated_by_name} 最后修改`]
    .filter(Boolean)
    .join(' · ');
  return (
    <li className="px-3 py-3 sm:px-4">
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
        {canLogin(a) && (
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
  const [harness, setHarness] = useState<AccountHarness>(initial.harness ?? 'claude');
  const [kind, setKind] = useState<Kind>(initial.kind ?? KINDS[initial.harness ?? 'claude'][0].value);
  const regions = REGIONS[harness];
  const [region, setRegion] = useState(initial.region ?? regions?.options[0].value ?? '');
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
  const webLogin = (harness === 'zcode' || harness === 'antigravity') && kind === 'subscription';
  const relay = (harness === 'claude' || harness === 'codebuddy') && kind === 'api_key';
  const hasModel = harness !== 'codex' && harness !== 'antigravity';
  const secretRequired = isNew && !pasteAuth;

  function pickHarness(next: AccountHarness) {
    setHarness(next);
    if (!KINDS[next].some((k) => k.value === kind)) setKind(KINDS[next][0].value);
    setRegion(REGIONS[next]?.options[0].value ?? '');
    setBaseUrl('');
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    setSaving(true);
    setError(null);
    const extra = {
      ...(secret.trim() && !webLogin ? {secret: secret.trim()} : {}),
      ...(relay ? {base_url: baseUrl.trim() || null} : {}),
      ...(regions ? {region} : {}),
      ...(hasModel ? {model: model.trim() || null} : {}),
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
              onChange={(e) => pickHarness(e.target.value as AccountHarness)}
              options={HARNESSES.map((h) => ({value: h, label: HARNESS_LABEL[h]}))}
            />
            <Select
              label="类型"
              value={kind}
              onChange={(e) => setKind(e.target.value as Kind)}
              options={KINDS[harness]}
              hint={harness === 'codebuddy' ? '订阅账号无法按账号隔离，继续使用服务器上 codebuddy 登录的账号' : undefined}
            />
          </div>
        )}
        {regions && (
          <Select
            label={regions.label}
            value={region}
            onChange={(e) => setRegion(e.target.value)}
            options={regions.options}
            hint={!isNew && webLogin ? '切换平台后需要重新登录' : undefined}
          />
        )}
        <TextInput
          label="名称"
          required
          maxLength={64}
          placeholder="例如：小王的 Max"
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
        {webLogin ? (
          <p className="mb-4 text-sm text-slate-600">
            {harness === 'antigravity'
              ? '保存后点「登录」，在浏览器里用对应成员的 Google 账号完成授权，再把授权码或回调链接粘贴回来即可，不需要填写密钥。'
              : `保存后点「登录」，在浏览器里用 ${region === 'bigmodel' ? '智谱 BigModel' : 'Z.ai'} 账号登录，不需要填写密钥。`}
          </p>
        ) : pasteAuth ? (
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
            label={harness === 'claude' ? '中转地址（可选）' : '自定义服务地址（可选）'}
            type="url"
            placeholder="https://api.example.com"
            value={baseUrl}
            onChange={(e) => setBaseUrl(e.target.value)}
            hint={
              harness === 'claude'
                ? '填写后以 ANTHROPIC_BASE_URL + ANTHROPIC_AUTH_TOKEN 方式使用'
                : '一般留空；私有部署时填写，作为 CODEBUDDY_BASE_URL 使用'
            }
          />
        )}
        {hasModel && (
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

/**
 * Runs the login on the server (`codex login --device-auth`,
 * `zcode login --no-browser`, or `agy login --no-browser`) and shows the link,
 * plus the device code for Codex or an authorization-code input for Antigravity.
 */
function LoginDialog({account, onClose}: {account: HarnessAccount; onClose(): void}) {
  const {authed} = useAuth();
  const [job, setJob] = useState<AccountLogin | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState<'code' | 'url' | null>(null);
  const [authCode, setAuthCode] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const path = `/api/accounts/${account.id}/login`;

  useEffect(() => {
    let alive = true;
    setJob(null);
    setError(null);
    setAuthCode('');
    authed<AccountLogin>(path, {method: 'POST'})
      .then((j) => alive && setJob(j))
      .catch((e: Error) => alive && setError(e.message));
    return () => {
      alive = false;
    };
  }, [authed, path, attempt]);

  const running = job?.status === 'running';
  const needsInput = Boolean(job?.needs_input);
  useEffect(() => {
    if (!running || needsInput) return;
    const timer = setInterval(() => {
      authed<AccountLogin>(path)
        .then(setJob)
        .catch((e: Error) => setError(e.message));
    }, 2000);
    return () => clearInterval(timer);
  }, [authed, path, running, needsInput]);

  async function cancel() {
    if (running) await authed(path, {method: 'DELETE'}).catch(() => undefined);
    onClose();
  }

  async function copy(text: string, which: 'code' | 'url') {
    if (await copyText(text)) setCopied(which);
  }

  async function submitCode(e: FormEvent) {
    e.preventDefault();
    const cleaned = authCode.trim();
    if (!cleaned) return;
    setSubmitting(true);
    setError(null);
    try {
      const next = await authed<AccountLogin>(`${path}/code`, {body: {code: cleaned}});
      setJob(next);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Modal open title={`登录 ${HARNESS_LABEL[account.harness]}：${account.name}`} onClose={cancel}>
      <Notice tone="error">{error}</Notice>
      {!job && !error && <Loading />}
      {job?.status === 'running' && (
        <div className="space-y-4">
          <p className="text-sm text-slate-700">
            {account.harness === 'antigravity'
              ? '1. 请账号主人在自己的浏览器打开下面的 Google 登录链接并完成授权；2. 将页面显示的授权码（或完整回调链接）粘贴到下方提交。'
              : account.harness === 'zcode'
                ? `请账号主人在自己的浏览器打开下面的链接，用 ${account.region === 'bigmodel' ? '智谱 BigModel' : 'Z.ai'} 账号登录并授权。完成后这里会自动更新。`
                : '请账号主人在自己的浏览器打开下面的链接，登录 ChatGPT 后输入登录码。完成后这里会自动更新，15 分钟内有效。'}
          </p>
          {job.url && (
            <div className="space-y-2">
              <a
                href={job.url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex cursor-pointer items-center gap-1 break-all text-sm font-medium text-indigo-700 hover:underline"
              >
                {job.url}
                <Icon name="external" size={14} />
              </a>
              {needsInput && (
                <div>
                  <Button size="sm" variant="secondary" onClick={() => void copy(job.url!, 'url')}>
                    <Icon name={copied === 'url' ? 'check' : 'copy'} size={14} />
                    {copied === 'url' ? '已复制链接' : '复制登录链接'}
                  </Button>
                </div>
              )}
            </div>
          )}
          {job.code && (
            <div className="flex flex-wrap items-center gap-3">
              <code className="rounded-lg bg-slate-100 px-4 py-2 font-mono text-2xl font-semibold tracking-widest text-slate-900">{job.code}</code>
              <Button size="sm" onClick={() => void copy(job.code!, 'code')}>
                <Icon name={copied === 'code' ? 'check' : 'copy'} size={14} />
                {copied === 'code' ? '已复制' : '复制'}
              </Button>
            </div>
          )}
          {needsInput ? (
            <form onSubmit={submitCode} className="space-y-3">
              <TextInput
                label="授权码或回调链接"
                required
                autoComplete="off"
                placeholder="粘贴浏览器显示的授权码，或 https://antigravity.google/oauth-callback?code=…"
                value={authCode}
                onChange={(e) => setAuthCode(e.target.value)}
              />
              <Button type="submit" variant="primary" disabled={submitting || !authCode.trim()}>
                {submitting ? '验证中…' : '提交授权码'}
              </Button>
            </form>
          ) : (
            <p className="text-xs text-slate-500">
              {account.harness === 'antigravity' ? '正在验证授权码…' : '等待登录中…'}
            </p>
          )}
        </div>
      )}
      {job?.status === 'done' && <Notice tone="info">登录成功，可以点「检测」确认额度是否可用。</Notice>}
      {job?.status === 'failed' && <Notice tone="error">{job.message || '登录失败'}</Notice>}
      <div className="mt-4 flex justify-end gap-2">
        {job?.status === 'failed' && (
          <Button variant="secondary" onClick={() => setAttempt((n) => n + 1)}>重新获取链接</Button>
        )}
        <Button variant={running ? 'secondary' : 'primary'} onClick={cancel}>{running ? '取消登录' : '完成'}</Button>
      </div>
    </Modal>
  );
}
