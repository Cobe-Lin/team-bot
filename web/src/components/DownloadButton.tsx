/**
 * @fileoverview A download button that shows progress and the outcome.
 *
 * A plain `<a download>` gives no feedback on phones (and does nothing in an
 * installed iOS web app), so the file is fetched here with a progress toast.
 * On touch screens it is then handed to the share sheet, which offers "save
 * to Photos/Files"; elsewhere it is saved as a regular download.
 */
import {useEffect, useRef, useState} from 'react';
import type {MouseEvent} from 'react';
import {createPortal} from 'react-dom';

import {Icon} from './icons';

type State =
  | {kind: 'idle'}
  | {kind: 'loading'; progress: number | null}
  | {kind: 'ready'; file: File}
  | {kind: 'done'; shared: boolean}
  | {kind: 'error'};

/** Fetches `href`, reporting the fraction received when the size is known. */
async function fetchFile(href: string, filename: string, onProgress: (p: number | null) => void, signal: AbortSignal) {
  const resp = await fetch(href, {signal});
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  const type = resp.headers.get('content-type') ?? '';
  const total = Number(resp.headers.get('content-length')) || 0;
  const chunks: Uint8Array[] = [];
  const reader = resp.body?.getReader();
  if (reader) {
    let loaded = 0;
    for (;;) {
      const {done, value} = await reader.read();
      if (done) break;
      chunks.push(value);
      loaded += value.length;
      onProgress(total ? loaded / total : null);
    }
  } else {
    chunks.push(new Uint8Array(await resp.arrayBuffer()));
  }
  return new File(chunks as BlobPart[], filename || 'download', {type});
}

/** Whether to offer the share sheet (phones and tablets that can share files). */
function canShareFile(file: File): boolean {
  return (
    window.matchMedia?.('(pointer: coarse)').matches === true &&
    typeof navigator.canShare === 'function' &&
    navigator.canShare({files: [file]})
  );
}

function saveAsDownload(file: File) {
  const url = URL.createObjectURL(file);
  const a = document.createElement('a');
  a.href = url;
  a.download = file.name;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

const VARIANTS = {
  overlay:
    'absolute right-1.5 bottom-1.5 size-8 rounded-full bg-black/60 text-white hover:bg-black/75 focus-visible:opacity-100 [@media(hover:hover)]:opacity-0 [@media(hover:hover)]:group-hover:opacity-100',
  plain: 'size-7 shrink-0 rounded-md text-slate-600 hover:bg-slate-100 hover:text-slate-900',
  lightbox: 'size-10 rounded-full bg-white/15 text-white hover:bg-white/25',
};

/**
 * Downloads `href` as `filename`.
 *
 * `overlay` floats over a media thumbnail's corner (shown on hover with a
 * mouse, always on touch screens); `lightbox` matches the image viewer.
 */
export function DownloadButton({
  href,
  filename,
  variant = 'plain',
}: {
  href: string;
  filename: string;
  variant?: keyof typeof VARIANTS;
}) {
  const [state, setState] = useState<State>({kind: 'idle'});
  const abort = useRef<AbortController | null>(null);
  useEffect(() => () => abort.current?.abort(), []);
  useEffect(() => {
    if (state.kind !== 'done' && state.kind !== 'error') return;
    const t = setTimeout(() => setState({kind: 'idle'}), state.kind === 'error' ? 4000 : 2500);
    return () => clearTimeout(t);
  }, [state]);

  const deliver = async (file: File) => {
    if (!canShareFile(file)) {
      saveAsDownload(file);
      setState({kind: 'done', shared: false});
      return;
    }
    try {
      await navigator.share({files: [file]});
      setState({kind: 'done', shared: true});
    } catch (err) {
      const name = (err as DOMException).name;
      // The share sheet needs a fresh tap once a long download has finished.
      if (name === 'NotAllowedError') setState({kind: 'ready', file});
      else if (name === 'AbortError') setState({kind: 'idle'});
      else setState({kind: 'error'});
    }
  };

  const start = async (e: MouseEvent) => {
    e.stopPropagation();
    if (state.kind === 'loading') return;
    if (state.kind === 'ready') return void deliver(state.file);
    abort.current = new AbortController();
    setState({kind: 'loading', progress: null});
    try {
      const file = await fetchFile(href, filename, (progress) => setState({kind: 'loading', progress}), abort.current.signal);
      await deliver(file);
    } catch (err) {
      if ((err as DOMException).name !== 'AbortError') setState({kind: 'error'});
    }
  };

  const label = filename ? `下载 ${filename}` : '下载';
  const busy = state.kind === 'loading';
  return (
    <>
      <button
        type="button"
        onClick={start}
        aria-label={label}
        title={label}
        aria-busy={busy}
        className={`inline-flex cursor-pointer items-center justify-center transition-opacity ${VARIANTS[variant]} ${
          state.kind !== 'idle' ? '!opacity-100' : ''
        }`}
      >
        {busy ? (
          <span aria-hidden className="inline-block size-4 animate-spin rounded-full border-2 border-current border-t-transparent" />
        ) : (
          <Icon name={state.kind === 'done' ? 'check' : 'download'} size={variant === 'lightbox' ? 18 : 16} />
        )}
      </button>
      {state.kind !== 'idle' && <Toast state={state} filename={filename} onSave={start} />}
    </>
  );
}

function Toast({state, filename, onSave}: {state: Exclude<State, {kind: 'idle'}>; filename: string; onSave(e: MouseEvent): void}) {
  let text: string;
  if (state.kind === 'loading') {
    text = state.progress === null ? '正在下载…' : `正在下载 ${Math.round(state.progress * 100)}%`;
  } else if (state.kind === 'ready') {
    text = '下载完成';
  } else if (state.kind === 'done') {
    text = state.shared ? '已完成' : '已下载';
  } else {
    text = '下载失败，请重试';
  }
  return createPortal(
    <div
      role="status"
      aria-live="polite"
      onClick={(e) => e.stopPropagation()}
      className="pointer-events-none fixed inset-x-0 z-[60] flex justify-center px-4"
      style={{bottom: 'calc(6rem + env(safe-area-inset-bottom))'}}
    >
      <div className="pointer-events-auto flex max-w-full items-center gap-3 rounded-full bg-slate-900 py-2 pr-2 pl-4 text-sm text-white shadow-lg">
        <span className="min-w-0 truncate">
          {text}
          {filename && <span className="text-slate-300"> · {filename}</span>}
        </span>
        {state.kind === 'loading' && state.progress !== null && (
          <span aria-hidden className="h-1 w-16 shrink-0 overflow-hidden rounded-full bg-white/25">
            <span className="block h-full bg-white transition-[width]" style={{width: `${state.progress * 100}%`}} />
          </span>
        )}
        {state.kind === 'ready' ? (
          <button
            type="button"
            onClick={onSave}
            className="shrink-0 cursor-pointer rounded-full bg-white px-3 py-1 font-medium text-slate-900 hover:bg-slate-100"
          >
            保存
          </button>
        ) : (
          <span className="w-2" />
        )}
      </div>
    </div>,
    document.body,
  );
}
