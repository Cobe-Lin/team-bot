/**
 * @fileoverview A size-capped image that opens a full-screen preview in the
 * page on click, instead of a new tab.
 */
import {useEffect, useState} from 'react';
import {createPortal} from 'react-dom';

import {Icon} from './icons';

const roundBtn =
  'inline-flex size-10 cursor-pointer items-center justify-center rounded-full bg-white/15 text-white hover:bg-white/25';

/**
 * Full-screen overlay showing one image; Esc or a click outside closes it.
 * `downloadHref`, when given, adds a button that saves the file.
 */
export function Lightbox({
  src,
  alt,
  downloadHref,
  onClose,
}: {
  src: string;
  alt: string;
  downloadHref?: string;
  onClose(): void;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    const overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      window.removeEventListener('keydown', onKey);
      document.body.style.overflow = overflow;
    };
  }, [onClose]);

  return createPortal(
    <div
      role="dialog"
      aria-modal="true"
      aria-label={alt || '图片预览'}
      onClick={onClose}
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/85 p-4 sm:p-10"
    >
      <img
        src={src}
        alt={alt}
        onClick={(e) => e.stopPropagation()}
        className="max-h-full max-w-full rounded-lg object-contain shadow-2xl"
      />
      <div className="absolute top-3 right-3 flex gap-2">
        {downloadHref && (
          <a
            href={downloadHref}
            download={alt || true}
            onClick={(e) => e.stopPropagation()}
            aria-label="下载"
            title="下载"
            className={roundBtn}
          >
            <Icon name="download" size={18} />
          </a>
        )}
        <a
          href={src}
          target="_blank"
          rel="noreferrer"
          onClick={(e) => e.stopPropagation()}
          aria-label="新标签页打开原图"
          title="新标签页打开原图"
          className={roundBtn}
        >
          <Icon name="external" size={18} />
        </a>
        <button type="button" onClick={onClose} aria-label="关闭预览" title="关闭" className={roundBtn}>
          <Icon name="close" size={18} />
        </button>
      </div>
    </div>,
    document.body,
  );
}

/** Thumbnail that opens {@link Lightbox} when clicked; `downloadHref` adds a save button. */
export function ImagePreview({
  src,
  alt = '',
  className = '',
  downloadHref,
}: {
  src: string;
  alt?: string;
  className?: string;
  downloadHref?: string;
}) {
  const [open, setOpen] = useState(false);
  return (
    <span className="group relative inline-block max-w-full align-top">
      <button
        type="button"
        onClick={() => setOpen(true)}
        aria-label={alt ? `预览 ${alt}` : '预览图片'}
        className="inline-block max-w-full cursor-zoom-in align-top"
      >
        <img src={src} alt={alt} loading="lazy" className={`max-w-full rounded-lg border border-slate-200 ${className}`} />
      </button>
      {downloadHref && <DownloadButton href={downloadHref} filename={alt} overlay />}
      {open && <Lightbox src={src} alt={alt} downloadHref={downloadHref} onClose={() => setOpen(false)} />}
    </span>
  );
}

/**
 * Saves a file. `overlay` floats it over a media thumbnail's corner, shown on
 * hover with a mouse and always on touch screens.
 */
export function DownloadButton({href, filename, overlay = false}: {href: string; filename: string; overlay?: boolean}) {
  const label = filename ? `下载 ${filename}` : '下载';
  return (
    <a
      href={href}
      download={filename || true}
      aria-label={label}
      title={label}
      className={
        overlay
          ? 'absolute right-1.5 bottom-1.5 inline-flex size-8 cursor-pointer items-center justify-center rounded-full bg-black/60 text-white transition-opacity hover:bg-black/75 focus-visible:opacity-100 [@media(hover:hover)]:opacity-0 [@media(hover:hover)]:group-hover:opacity-100'
          : 'inline-flex size-7 shrink-0 cursor-pointer items-center justify-center rounded-md text-slate-600 hover:bg-slate-100 hover:text-slate-900'
      }
    >
      <Icon name="download" size={overlay ? 16 : 15} />
    </a>
  );
}
