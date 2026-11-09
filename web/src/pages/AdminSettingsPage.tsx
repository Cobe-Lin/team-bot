/**
 * @fileoverview Instance settings for admins: harness CLIs, image generation and the tool bot.
 */
import {useEffect, useState} from 'react';
import type {FormEvent} from 'react';
import {Link, useLocation} from 'react-router';

import {useAuth} from '../auth';
import {HarnessList} from '../components/HarnessList';
import {Icon} from '../components/icons';
import {Button, Card, Loading, Notice, PageHeader, Select, TextInput} from '../components/ui';
import {useApi} from '../hooks';
import {modelOptions} from '../types';
import type {Harness, ImageTestResult, InstanceSettings} from '../types';

/** Edits instance-wide settings. Secrets are write-only. */
export function AdminSettingsPage() {
  const {authed} = useAuth();
  const settings = useApi<InstanceSettings>('/api/admin/settings');
  const harnesses = useApi<Harness[]>('/api/harnesses');
  const [form, setForm] = useState({image_api_base: '', image_model: '', tool_harness: '', tool_model: ''});
  const [key, setKey] = useState('');
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);
  const {hash} = useLocation();
  const loaded = Boolean(settings.data && harnesses.data);

  useEffect(() => {
    if (loaded && hash === '#harnesses') document.getElementById('harnesses')?.scrollIntoView({block: 'start'});
  }, [loaded, hash]);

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

  useEffect(() => {
    const s = settings.data;
    if (!s) return;
    setForm({
      image_api_base: s.image_api_base ?? '',
      image_model: s.image_model ?? '',
      tool_harness: s.tool_harness ?? '',
      tool_model: s.tool_model ?? '',
    });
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
  const harness = harnesses.data?.find((h) => h.name === form.tool_harness);
  return (
    <section>
      <PageHeader title="系统设置" subtitle="这些设置对所有用户生效，优先于环境变量。" />
      <Notice tone="error">{error ?? settings.error}</Notice>
      <Notice tone="info">{message}</Notice>
      <Card className="mb-4 p-5">
        <div id="harnesses" className="mb-1 flex scroll-mt-10 flex-wrap items-center justify-between gap-2">
          <h2 className="font-medium">Harness</h2>
          <Button size="sm" disabled={checking} onClick={() => void recheck()}>
            <Icon name="check" size={16} />
            {checking ? '检测中…' : '重新检测'}
          </Button>
        </div>
        <p className="mb-2 text-sm text-slate-500">
          Bot 通过服务器上的这些 CLI 运行。这里只管安装和版本，未安装的可以一键安装（需要服务器已装 Node.js）；账号登录和 API Key 统一在{' '}
          <Link to="/accounts" className="cursor-pointer font-medium text-indigo-700 underline">
            模型账号
          </Link>{' '}
          页管理。
        </p>
        {harnesses.data ? (
          <HarnessList harnesses={harnesses.data} onChanged={harnesses.reload} />
        ) : (
          <Notice tone="error">{harnesses.error}</Notice>
        )}
      </Card>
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
        <Card className="p-5">
          <h2 className="mb-1 font-medium">工具 Bot</h2>
          <p className="mb-4 text-sm text-slate-500">用于把自然语言转换成定时任务等后台小任务。</p>
          <Select
            label="运行时"
            value={form.tool_harness}
            onChange={(e) => setForm({...form, tool_harness: e.target.value, tool_model: ''})}
            options={(harnesses.data ?? []).map((h) => ({
              value: h.name,
              label: h.available ? h.label : `${h.label}（不可用）`,
              disabled: !h.available,
            }))}
          />
          <Select
            label="模型"
            value={form.tool_model}
            onChange={(e) => setForm({...form, tool_model: e.target.value})}
            options={modelOptions(harness?.models ?? [], form.tool_model)}
          />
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
