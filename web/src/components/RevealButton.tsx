/**
 * @fileoverview A button that reveals a chat attachment in the server's file
 * manager (Finder on a self-hosted Mac). Meaningful when the browser and the
 * server share a machine; a remote server opens the folder over there.
 */
import {useState} from 'react';

import {useAuth} from '../auth';
import {Icon} from './icons';
import {Button} from './ui';

/** Visual variants, mirroring {@link DownloadButton}. */
const VARIANTS = {
  plain: '',
  overlay:
    'absolute right-11 bottom-1.5 size-8 rounded-full bg-black/60 text-white hover:bg-black/75 [@media(hover:hover)]:opacity-0 [@media(hover:hover)]:group-hover:opacity-100',
  lightbox: 'size-10 rounded-full bg-white/15 text-white hover:bg-white/25',
} as const;

/**
 * Posts the reveal call and reports failures with an alert. `overlay` floats
 * beside the corner button on media thumbnails; `lightbox` matches the
 * full-screen image viewer.
 */
export function RevealButton({
  chatId,
  attachmentId,
  filename,
  variant = 'plain',
}: {
  chatId: number;
  attachmentId: number;
  filename: string;
  variant?: keyof typeof VARIANTS;
}) {
  const {authed} = useAuth();
  const [busy, setBusy] = useState(false);

  async function run() {
    setBusy(true);
    try {
      const out = await authed<{ok: boolean; error?: string}>(
        `/api/chats/${chatId}/attachments/${attachmentId}/reveal`,
        {method: 'POST'},
      );
      if (!out.ok && out.error) window.alert(`打不开所在文件夹：${out.error}`);
    } catch (e) {
      window.alert(`打不开所在文件夹：${(e as Error).message}`);
    } finally {
      setBusy(false);
    }
  }

  const label = `在文件夹中显示 ${filename}`;
  if (variant === 'plain') {
    return (
      <Button size="sm" variant="ghost" disabled={busy} onClick={run} aria-label={label} title={label}>
        <Icon name="folder" size={14} />
      </Button>
    );
  }
  return (
    <button
      type="button"
      onClick={(e) => {
        e.stopPropagation(); // keep the lightbox open
        void run();
      }}
      disabled={busy}
      aria-label={label}
      title={label}
      className={`inline-flex cursor-pointer items-center justify-center transition-opacity disabled:cursor-not-allowed disabled:opacity-50 ${VARIANTS[variant]}`}
    >
      <Icon name="folder" size={variant === 'lightbox' ? 18 : 16} />
    </button>
  );
}
