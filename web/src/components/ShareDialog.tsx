/**
 * @fileoverview Creating a share link for selected chat messages, and the
 * copy-link control reused by the shared page.
 */
import {useState} from 'react';

import {useAuth} from '../auth';
import {copyText} from '../clipboard';
import {Icon} from './icons';
import {Button, Modal, Notice, TextInput} from './ui';

/** A created share link, as returned by the API. */
export interface ShareLink {
  token: string;
  path: string;
  title: string;
  visibility: 'login' | 'public';
  message_count: number;
  created_at: string;
}

/** Most messages one link may hold (matches the server). */
export const MAX_SHARE = 200;

/** Absolute URL of a share path on the current origin. */
export function shareUrl(path: string): string {
  return `${window.location.origin}${path}`;
}

/** Copies `url`; also offers the system share sheet where there is one (phones). */
export function CopyLink({url, title}: {url: string; title: string}) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    if (await copyText(url)) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } else {
      window.prompt('复制这个链接', url);
    }
  };
  const canShare = typeof navigator.share === 'function';
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Button size="sm" onClick={copy} aria-live="polite">
        <Icon name={copied ? 'check' : 'copy'} size={14} />
        {copied ? '已复制' : '复制链接'}
      </Button>
      {canShare && (
        <Button size="sm" variant="ghost" onClick={() => navigator.share({title, url}).catch(() => undefined)}>
          <Icon name="share" size={14} />
          发送到…
        </Button>
      )}
    </div>
  );
}

const VISIBILITY = [
  {value: 'login', label: '登录用户可见', hint: '打开链接的人需要登录 team-bot'},
  {value: 'public', label: '任何人可见', hint: '拿到链接的人无需登录即可查看，包括附件'},
] as const;

/** Dialog that turns the selected messages into a link. */
export function ShareDialog({
  open,
  chatId,
  messageIds,
  onClose,
  onCreated,
}: {
  open: boolean;
  chatId: number;
  messageIds: number[];
  onClose(): void;
  /** Called once the link exists, so the caller can leave selection mode. */
  onCreated?(): void;
}) {
  const {authed} = useAuth();
  const [title, setTitle] = useState('');
  const [visibility, setVisibility] = useState<ShareLink['visibility']>('login');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [link, setLink] = useState<ShareLink | null>(null);

  const close = () => {
    setTitle('');
    setVisibility('login');
    setError(null);
    setLink(null);
    onClose();
  };

  const create = async () => {
    setBusy(true);
    setError(null);
    try {
      const made = await authed<ShareLink>(`/api/chats/${chatId}/shares`, {
        body: {message_ids: messageIds, title, visibility},
      });
      setLink(made);
      onCreated?.();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal open={open} title={link ? '链接已生成' : `分享 ${messageIds.length} 条消息`} onClose={close}>
      {link ? (
        <div>
          <p className="text-sm text-slate-600">
            {link.visibility === 'public' ? '任何拿到链接的人都能查看。' : '登录 team-bot 的用户可以查看。'}
            打开链接后，你可以随时停止分享。
          </p>
          <div className="mt-3 flex items-center gap-2 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2">
            <Icon name="link" size={16} className="shrink-0 text-slate-500" />
            <a
              href={link.path}
              target="_blank"
              rel="noreferrer"
              className="min-w-0 flex-1 cursor-pointer truncate text-sm text-indigo-700 hover:underline"
            >
              {shareUrl(link.path)}
            </a>
          </div>
          <div className="mt-4 flex flex-wrap items-center justify-between gap-2">
            <CopyLink url={shareUrl(link.path)} title={link.title} />
            <Button variant="primary" onClick={close}>
              完成
            </Button>
          </div>
        </div>
      ) : (
        <div>
          <Notice tone="error">{error}</Notice>
          <TextInput
            label="标题"
            placeholder="留空则用会话名称"
            maxLength={120}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
          />
          <fieldset className="mb-4">
            <legend className="mb-1 text-sm font-medium text-slate-700">谁可以查看</legend>
            {VISIBILITY.map((v) => (
              <label key={v.value} className="flex cursor-pointer items-start gap-2.5 rounded-lg px-2 py-1.5 hover:bg-slate-50">
                <input
                  type="radio"
                  name="share-visibility"
                  value={v.value}
                  checked={visibility === v.value}
                  onChange={() => setVisibility(v.value)}
                  className="mt-0.5 size-4 accent-indigo-600"
                />
                <span>
                  <span className="block text-sm text-slate-800">{v.label}</span>
                  <span className="block text-xs text-slate-500">{v.hint}</span>
                </span>
              </label>
            ))}
          </fieldset>
          <p className="mb-4 text-xs text-slate-500">链接只包含选中消息的文字和附件，不包含 Bot 的处理过程。</p>
          <div className="flex justify-end gap-2">
            <Button onClick={close}>取消</Button>
            <Button variant="primary" onClick={create} disabled={busy || messageIds.length === 0}>
              {busy ? '生成中…' : '生成链接'}
            </Button>
          </div>
        </div>
      )}
    </Modal>
  );
}
