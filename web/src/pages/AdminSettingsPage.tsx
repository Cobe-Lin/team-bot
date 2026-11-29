/**
 * @fileoverview Instance settings for admins: AI avatar generation and Feishu
 * meeting credentials. Harness CLIs and accounts live on the 模型 page, the
 * background tasks' runtime on the 后台助手 system bot.
 */
import {useEffect, useState} from 'react';
import type {FormEvent} from 'react';
import {Navigate, useLocation} from 'react-router';

import {useAuth} from '../auth';
import {Button, Card, Loading, Notice, PageHeader, TextInput} from '../components/ui';
import {useApi} from '../hooks';
import type {FeishuTestResult, ImageTestResult, InstanceSettings} from '../types';

/** Edits instance-wide settings. Secrets are write-only. */
export function AdminSettingsPage() {
  const {hash} = useLocation();
  // Old links to the harness section now go to the 模型 page.
  if (hash === '#harnesses') return <Navigate to="/models" replace />;
  return (
    <>
      <ImageSettings />
      <FeishuSettings />
    </>
  );
}

function ImageSettings() {
  const {authed} = useAuth();
  const settings = useApi<InstanceSettings>('/api/admin/settings');
  const [form, setForm] = useState({image_api_base: '', image_model: ''});
  const [key, setKey] = useState('');
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const s = settings.data;
    if (!s) return;
    setForm({image_api_base: s.image_api_base ?? '', image_model: s.image_model ?? ''});
  }, [settings.data]);

  async function save(body: Record<string, string>) {
    setError(null);
    setMessage(null);
    try {
      settings.setData(await authed<InstanceSettings>('/api/admin/settings', {method: 'PUT', body}));
      setKey('');
      setMessage('已保存');
    } catch (e) {
      setError((e as Error).message);
    }
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    void save(key ? {...form, image_api_key: key} : form);
  }

  if (!settings.data) return <Loading />;
  return (
    <section>
      <PageHeader title="系统设置" subtitle="这些设置对所有用户生效，优先于环境变量。" />
      <Notice tone="error">{error ?? settings.error}</Notice>
      <Notice tone="info">{message}</Notice>
      <form onSubmit={onSubmit} className="space-y-4">
        <Card className="p-5">
          <h2 className="mb-1 font-medium">头像生成</h2>
          <p className="mb-4 text-sm text-slate-500">OpenAI 兼容的 images 接口。未配置时 bot 使用自动生成的几何头像。</p>
          <TextInput
            label="接口地址"
            placeholder="https://example.com/v1"
            value={form.image_api_base}
            onChange={(e) => setForm({...form, image_api_base: e.target.value})}
          />
          <TextInput
            label="API Key"
            type="password"
            autoComplete="off"
            placeholder={settings.data.image_api_key_set ? '已设置（留空保持不变）' : '未设置'}
            value={key}
            onChange={(e) => setKey(e.target.value)}
          />
          {settings.data.image_api_key_set && (
            <Button size="sm" variant="danger" onClick={() => void save({image_api_key: ''})}>
              清除 Key
            </Button>
          )}
          <div className="mt-4">
            <TextInput label="模型" value={form.image_model} onChange={(e) => setForm({...form, image_model: e.target.value})} />
          </div>
          <ImageTest base={form.image_api_base} model={form.image_model} apiKey={key} />
        </Card>
        <Button type="submit" variant="primary">
          保存
        </Button>
      </form>
    </section>
  );
}

/**
 * Generates one real image with the form's current values (unsaved ones too).
 * Empty fields fall back to the saved settings on the server.
 */
function ImageTest({base, model, apiKey}: {base: string; model: string; apiKey: string}) {
  const {authed} = useAuth();
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<ImageTestResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function run() {
    setBusy(true);
    setResult(null);
    setError(null);
    try {
      const body = {image_api_base: base, image_model: model, ...(apiKey ? {image_api_key: apiKey} : {})};
      setResult(await authed<ImageTestResult>('/api/admin/settings/image/test', {body}));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const seconds = result ? (result.elapsed_ms / 1000).toFixed(1) : '';
  return (
    <div className="mt-2 border-t border-slate-200 pt-4">
      <div className="flex flex-wrap items-center gap-3">
        <Button size="sm" disabled={busy} onClick={() => void run()}>
          {busy ? '测试中…' : '测试连接'}
        </Button>
        <span className="text-xs text-slate-500">用表单里的值真实生成一张小图，未保存的修改也会被测试；会产生一次生成费用。</span>
      </div>
      <div className="mt-3" aria-live="polite">
        <Notice tone="error">{error}</Notice>
        {result && !result.ok && (
          <Notice tone="error">
            连接失败：{result.error}
            {result.hint && <span className="mt-1 block">{result.hint}</span>}
          </Notice>
        )}
        {result?.ok && (
          <div className="flex items-center gap-3 rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-800" role="status">
            {result.preview && <img src={result.preview} alt="测试生成的图片" className="h-16 w-16 shrink-0 rounded-lg object-cover" />}
            <span>
              连接正常，用时 {seconds} 秒，返回 {result.format?.toUpperCase()} 图片 {Math.round((result.size ?? 0) / 1024)} KB。
            </span>
          </div>
        )}
      </div>
    </div>
  );
}

/** Feishu app credentials for fetching meeting minutes. */
function FeishuSettings() {
  const {authed} = useAuth();
  const settings = useApi<InstanceSettings>('/api/admin/settings');
  const [appId, setAppId] = useState('');
  const [secret, setSecret] = useState('');
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const s = settings.data;
    if (!s) return;
    setAppId(s.feishu_app_id ?? '');
  }, [settings.data]);

  async function save(body: Record<string, string>) {
    setError(null);
    setMessage(null);
    try {
      settings.setData(await authed<InstanceSettings>('/api/admin/settings', {method: 'PUT', body}));
      setSecret('');
      setMessage('已保存');
    } catch (e) {
      setError((e as Error).message);
    }
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    void save(secret ? {feishu_app_id: appId, feishu_app_secret: secret} : {feishu_app_id: appId});
  }

  if (!settings.data) return <Loading />;
  return (
    <section className="mt-6">
      <Notice tone="error">{error}</Notice>
      <Notice tone="info">{message}</Notice>
      <form onSubmit={onSubmit} className="space-y-4">
        <Card className="p-5">
          <h2 className="mb-1 font-medium">会议集成（飞书）</h2>
          <p className="mb-4 text-sm text-slate-500">
            用于 bot 在会议结束后拉取飞书妙记。需要一个企业自建应用的 App ID 和 App Secret，
            并在开放平台开通「云会议管理」「妙记」相关权限。
          </p>
          <TextInput
            label="App ID"
            placeholder="cli_xxxxxxxx"
            value={appId}
            onChange={(e) => setAppId(e.target.value)}
          />
          <TextInput
            label="App Secret"
            type="password"
            autoComplete="off"
            placeholder={settings.data.feishu_app_secret_set ? '已设置（留空保持不变）' : '未设置'}
            value={secret}
            onChange={(e) => setSecret(e.target.value)}
          />
          {settings.data.feishu_app_secret_set && (
            <Button size="sm" variant="danger" onClick={() => void save({feishu_app_secret: ''})}>
              清除 Secret
            </Button>
          )}
          <FeishuTest appId={appId} secret={secret} />
        </Card>
        <Button type="submit" variant="primary">
          保存
        </Button>
      </form>
    </section>
  );
}

/** Verifies the credentials by fetching one tenant access token. */
function FeishuTest({appId, secret}: {appId: string; secret: string}) {
  const {authed} = useAuth();
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<FeishuTestResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function run() {
    setBusy(true);
    setResult(null);
    setError(null);
    try {
      const body = {feishu_app_id: appId, ...(secret ? {feishu_app_secret: secret} : {})};
      setResult(await authed<FeishuTestResult>('/api/admin/settings/feishu/test', {body}));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const seconds = result ? (result.elapsed_ms / 1000).toFixed(1) : '';
  return (
    <div className="mt-2 border-t border-slate-200 pt-4">
      <div className="flex flex-wrap items-center gap-3">
        <Button size="sm" disabled={busy} onClick={() => void run()}>
          {busy ? '测试中…' : '测试连接'}
        </Button>
        <span className="text-xs text-slate-500">验证凭证能否换取 tenant access token；未保存的修改也会被测试。</span>
      </div>
      <div className="mt-3" aria-live="polite">
        <Notice tone="error">{error}</Notice>
        {result && !result.ok && (
          <Notice tone="error">
            连接失败：{result.error}
            {result.hint && <span className="mt-1 block">{result.hint}</span>}
          </Notice>
        )}
        {result?.ok && (
          <div
            className="rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-800"
            role="status"
          >
            连接正常，用时 {seconds} 秒{result.app_name ? `，应用「${result.app_name}」` : ''}。
          </div>
        )}
      </div>
    </div>
  );
}
