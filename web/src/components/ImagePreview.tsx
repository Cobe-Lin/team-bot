/**
 * @fileoverview A size-capped image that opens a full-screen preview in the
 * page on click, instead of a new tab.
 */
import {useEffect, useState} from 'react';
import type {ReactNode} from 'react';
import {createPortal} from 'react-dom';

import {DownloadButton} from './DownloadButton';
import {Icon} from './icons';

const roundBtn =
  'inline-flex size-10 cursor-pointer items-center justify-center rounded-full bg-white/15 text-white hover:bg-white/25';

/**
 * Full-screen overlay showing one image; Esc or a click outside closes it.
 * `downloadHref`, when given, adds a button that saves the file; `action`
 * adds one more control beside it.
 */
export function Lightbox({
  src,
  alt,
  downloadHref,
  action,
  onClose,
}: {
  src: string;
  alt: string;
  downloadHref?: string;
  action?: ReactNode;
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
        {action}
        {downloadHref && (
          <DownloadButton href={downloadHref} filename={alt} variant="lightbox" />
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
  action,
}: {
  src: string;
  alt?: string;
  className?: string;
  downloadHref?: string;
  /** Renders an extra control beside the corner download button and in the viewer. */
  action?: (variant: 'overlay' | 'lightbox') => ReactNode;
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
      {downloadHref && <DownloadButton href={downloadHref} filename={alt} variant="overlay" />}
      {action?.('overlay')}
      {open && (
        <Lightbox
          src={src}
          alt={alt}
          downloadHref={downloadHref}
          action={action?.('lightbox')}
          onClose={() => setOpen(false)}
        />
      )}
    </span>
  );
}

