/**
 * @fileoverview Harness CLIs on the server: status, one-click install and next steps.
 */
import {useEffect, useState} from 'react';
import type {ReactNode} from 'react';
import {Link} from 'react-router';

import {useAuth} from '../auth';
import type {Harness, HarnessInstall} from '../types';
import {Icon} from './icons';
import {Badge, Button, Notice} from './ui';

const POLL_MS = 1500;

/** Harnesses whose logins and API keys are managed on the 模型 page. */
const ACCOUNT_HARNESSES = ['claude', 'codex', 'codebuddy', 'zcode'];

/**
 * What to do after installing: account harnesses point to their accounts on
 * the 模型 page, the rest keep the server's own login hint.
 */
function nextStep(harness: Harness): ReactNode {
  if (ACCOUNT_HARNESSES.includes(harness.name)) {
    return (
      <>
        在{' '}
        <Link to={`/models#${harness.name}`} className="cursor-pointer font-medium text-indigo-700 underline">
          模型
        </Link>{' '}
        页添加订阅账号或 API Key（也可以在服务器上登录作为兜底）
      </>
    );
  }
  return harness.login_hint ?? null;
}

/**
 * Installs one harness and follows the job until it finishes.
 *
 * @param name Harness name.
 * @param initial Latest job the list already knows about.
 * @param onDone Called once a job this hook followed finishes.
 */
export function useHarnessInstall(name: string, initial: HarnessInstall | null | undefined, onDone: () => void) {
  const {authed} = useAuth();
  const [job, setJob] = useState<HarnessInstall | null>(initial ?? null);
  const [error, setError] = useState<string | null>(null);
  const running = job?.status === 'running';

  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => {
      authed<HarnessInstall>(`/api/harnesses/${name}/install`).then(
        (next) => {
          setJob(next);
          if (next.status !== 'running') onDone();
        },
        (e: Error) => setError(e.message),
      );
    }, POLL_MS);
    return () => window.clearInterval(timer);
    // `authed` changes identity on token refresh; restarting the poll then is unnecessary.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [name, running]);

  async function start() {
    setError(null);
    try {
      setJob(
        await authed<HarnessInstall>(`/api/harnesses/${name}/install`, {
          method: 'POST',
        }),
      );
    } catch (e) {
      setError((e as Error).message);
    }
  }

  return {job, error, start};
}

/** Live output and outcome of an install job, plus what to do next. */
export function InstallProgress({job, loginHint}: {job: HarnessInstall; loginHint?: ReactNode}) {
  const [open, setOpen] = useState(job.status !== 'succeeded');
  const tail = job.log.slice(-12);
  return (
    <div className="mt-2 space-y-2" aria-live="polite">
      {job.status === 'running' && (
        <p className="flex items-center gap-2 text-sm text-slate-600" role="status">
          <span
            className="h-3 w-3 animate-spin rounded-full border-2 border-slate-300 border-t-slate-700"
            aria-hidden
          />
          正在安装，通常需要半分钟到几分钟…
        </p>
      )}
      {job.status === 'failed' && <Notice tone="error">安装失败：{job.error}</Notice>}
      {job.status === 'succeeded' && (
        <div className="rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-800" role="status">
          <p className="flex items-center gap-1.5 font-medium">
            <Icon name="check" size={16} />
            安装完成
          </p>
          {loginHint && <p className="mt-1">下一步：{loginHint}</p>}
        </div>
      )}
      {tail.length > 0 && (
        <div>
          <button
            type="button"
            className="flex cursor-pointer items-center gap-1 text-xs text-slate-600 hover:text-slate-900"
            aria-expanded={open}
            onClick={() => setOpen(!open)}
          >
            <Icon name="terminal" size={14} />
            {open ? '收起安装日志' : '查看安装日志'}
          </button>
          {open && (
            <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap break-all rounded-lg bg-slate-900 p-3 text-xs leading-relaxed text-slate-100">
              {tail.join('\n')}
            </pre>
          )}
        </div>
      )}
    </div>
  );
}

/**
 * Install status and version of one harness, with the install button for admins.
 *
 * @param harness From `GET /api/harnesses`.
 * @param onChanged Reloads the list once an install finishes.
 * @param title Replaces the harness label, e.g. with a heading.
 * @param loginHint Overrides what to do after installing.
 */
export function HarnessStatus({
  harness,
  onChanged,
  title,
  loginHint,
}: {
  harness: Harness;
  onChanged: () => void;
  title?: ReactNode;
  loginHint?: ReactNode;
}) {
  const {user} = useAuth();
  const admin = Boolean(user?.is_admin);
  const {job, error, start} = useHarnessInstall(harness.name, harness.install, onChanged);
  const installable = Boolean(harness.install_command);
  const hint = loginHint === undefined ? nextStep(harness) : loginHint;
  return (
    <div>
      <div className="flex items-center justify-between gap-3">
        <div className="min-w-0 flex-1">
          <p className="flex flex-wrap items-center gap-2 font-medium text-slate-900">
            {title ?? harness.label}
            {harness.available ? (
              <Badge tone="emerald">已安装</Badge>
            ) : harness.found ? (
              <Badge tone="red">无法运行</Badge>
            ) : (
              <Badge tone="amber">未安装</Badge>
            )}
          </p>
          <p className="mt-0.5 break-all text-xs text-slate-500">
            {harness.available
              ? (harness.version ?? harness.detail)
              : installable
                ? harness.install_command
                : harness.detail}
          </p>
        </div>
        {!harness.available && installable && admin && (
          <Button
            size="sm"
            variant="primary"
            className="shrink-0"
            disabled={job?.status === 'running'}
            onClick={() => void start()}
          >
            <Icon name="download" size={16} />
            {job?.status === 'running' ? '安装中…' : job?.status === 'failed' ? '重试安装' : '安装'}
          </Button>
        )}
      </div>
      <Notice tone="error">{error}</Notice>
      {job && <InstallProgress job={job} loginHint={hint} />}
      {!harness.available && harness.found && (
        <p className="mt-1 text-xs text-slate-500">请在服务器上检查或升级这个 CLI，然后点「重新检测」。</p>
      )}
      {!harness.available && !harness.found && installable && !admin && (
        <p className="mt-1 text-xs text-slate-500">需要的话请管理员在这里一键安装。</p>
      )}
      {harness.available && !job && hint && <p className="mt-1 text-xs text-slate-500">首次使用：{hint}</p>}
    </div>
  );
}

/**
 * Every harness the server knows, with an install button for missing ones.
 *
 * @param harnesses From `GET /api/harnesses`.
 * @param onChanged Reloads the list (after an install finishes or a recheck).
 */
export function HarnessList({harnesses, onChanged}: {harnesses: Harness[]; onChanged: () => void}) {
  return (
    <ul className="divide-y divide-slate-100">
      {harnesses.map((h) => (
        <li key={h.name} className="py-3">
          <HarnessStatus harness={h} onChanged={onChanged} />
        </li>
      ))}
    </ul>
  );
}

/**
 * Note under a harness picker: installs the selected harness when it is
 * missing, and points to the other ones that could be installed.
 *
 * @param harnesses From `GET /api/harnesses`.
 * @param selected Name of the harness picked in the form.
 * @param onChanged Reloads the list once an install finishes.
 */
export function HarnessInstallHint({
  harnesses,
  selected,
  onChanged,
}: {
  harnesses: Harness[];
  selected: string;
  onChanged: () => void;
}) {
  const {user} = useAuth();
  const current = harnesses.find((h) => h.name === selected);
  const missing = harnesses.filter((h) => !h.available && h.install_command);
  if (current && !current.available) {
    return (
      <SelectedMissing key={current.name} harness={current} admin={Boolean(user?.is_admin)} onChanged={onChanged} />
    );
  }
  if (missing.length === 0) return null;
  return (
    <p className="-mt-1 mb-3 text-xs text-slate-500">
      还有 {missing.length} 个 Harness 未安装（
      {missing.map((h) => h.label).join('、')}）。
      {user?.is_admin ? (
        <Link to="/models" className="cursor-pointer font-medium text-indigo-700 hover:underline">
          去「模型配置」页一键安装
        </Link>
      ) : (
        '需要的话请管理员在「模型配置」页安装。'
      )}
    </p>
  );
}

function SelectedMissing({harness, admin, onChanged}: {harness: Harness; admin: boolean; onChanged: () => void}) {
  const {job, error, start} = useHarnessInstall(harness.name, harness.install, onChanged);
  return (
    <div className="-mt-1 mb-3 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
      <p>
        {harness.found
          ? `服务器上的 ${harness.label} 无法运行（${harness.detail}），这个 Bot 暂时无法回复。`
          : `服务器上还没有安装 ${harness.label}，这个 Bot 暂时无法运行。`}
      </p>
      {harness.install_command && admin && (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <Button size="sm" variant="primary" disabled={job?.status === 'running'} onClick={() => void start()}>
            <Icon name="download" size={16} />
            {job?.status === 'running' ? '安装中…' : job?.status === 'failed' ? '重试安装' : `安装 ${harness.label}`}
          </Button>
          <code className="break-all text-xs text-amber-800">{harness.install_command}</code>
        </div>
      )}
      {harness.install_command && !admin && <p className="mt-1">请管理员在「模型配置」页一键安装。</p>}
      {!harness.install_command && harness.detail && <p className="mt-1 break-all text-xs">{harness.detail}</p>}
      <Notice tone="error">{error}</Notice>
      {job && <InstallProgress job={job} loginHint={nextStep(harness)} />}
    </div>
  );
}
