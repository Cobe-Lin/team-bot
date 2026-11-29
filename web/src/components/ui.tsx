/**
 * @fileoverview Shared UI primitives: buttons, form controls, cards, badges,
 * modal, page header and empty/loading states. Indigo accent on slate.
 */
import {useEffect, useId, useRef, useState} from 'react';

import {Icon} from './icons';
import type {
  ButtonHTMLAttributes,
  InputHTMLAttributes,
  ReactNode,
  SelectHTMLAttributes,
  SyntheticEvent,
  TextareaHTMLAttributes,
} from 'react';

type Variant = 'primary' | 'secondary' | 'ghost' | 'danger';

const VARIANTS: Record<Variant, string> = {
  primary: 'bg-indigo-600 text-white hover:bg-indigo-500',
  secondary: 'border border-slate-300 bg-white text-slate-700 hover:bg-slate-50',
  ghost: 'text-slate-600 hover:bg-slate-100 hover:text-slate-900',
  danger: 'border border-red-200 bg-white text-red-600 hover:bg-red-50',
};

/** Button with visual variants; `size="sm"` for inline actions. */
export function Button({
  variant = 'secondary',
  size = 'md',
  className = '',
  ...props
}: {variant?: Variant; size?: 'sm' | 'md'} & ButtonHTMLAttributes<HTMLButtonElement>) {
  const pad = size === 'sm' ? 'px-2.5 py-1 text-sm' : 'px-4 py-2 text-sm';
  return (
    <button
      type="button"
      {...props}
      className={`inline-flex cursor-pointer items-center justify-center gap-1.5 rounded-full font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-500 disabled:cursor-not-allowed disabled:opacity-50 ${pad} ${VARIANTS[variant]} ${className}`}
    />
  );
}

const CONTROL =
  'block w-full rounded-xl border border-slate-200 bg-slate-100 px-3 py-2 text-base text-slate-900 outline-none transition placeholder:text-slate-500 focus:border-slate-400 focus:bg-white focus:ring-2 focus:ring-slate-200 sm:text-sm';

/** Label + control wrapper with optional hint. */
function Labeled({label, hint, id, children}: {label: string; hint?: ReactNode; id: string; children: ReactNode}) {
  return (
    <div className="mb-4">
      <label htmlFor={id} className="mb-1 block text-sm font-medium text-slate-700">
        {label}
      </label>
      {children}
      {hint && <p className="mt-1 text-xs text-slate-500">{hint}</p>}
    </div>
  );
}

/** Labeled text input. */
export function TextInput({label, hint, ...props}: {label: string; hint?: ReactNode} & InputHTMLAttributes<HTMLInputElement>) {
  const id = useId();
  return (
    <Labeled label={label} hint={hint} id={id}>
      <input id={id} {...props} className={CONTROL} />
    </Labeled>
  );
}

/** Labeled multi-line input. */
export function TextArea({label, hint, ...props}: {label: string; hint?: ReactNode} & TextareaHTMLAttributes<HTMLTextAreaElement>) {
  const id = useId();
  return (
    <Labeled label={label} hint={hint} id={id}>
      <textarea id={id} {...props} className={`${CONTROL} font-mono in-data-maximized:min-h-[calc(100dvh-26rem)]`} />
    </Labeled>
  );
}

/** Labeled select. */
export function Select({
  label,
  hint,
  options,
  ...props
}: {
  label: string;
  hint?: ReactNode;
  options: {value: string; label: string; disabled?: boolean}[];
} & SelectHTMLAttributes<HTMLSelectElement>) {
  const id = useId();
  return (
    <Labeled label={label} hint={hint} id={id}>
      <span className="relative block">
        <select id={id} {...props} className={`${CONTROL} cursor-pointer appearance-none pr-9`}>
          {options.map((o) => (
            <option key={o.value} value={o.value} disabled={o.disabled}>
              {o.label}
            </option>
          ))}
        </select>
        <Icon
          name="chevron"
          size={14}
          className="pointer-events-none absolute top-1/2 right-3 -translate-y-1/2 rotate-90 text-slate-500"
        />
      </span>
    </Labeled>
  );
}

/** Checkbox styled as a toggle row. */
export function Toggle({
  label,
  hint,
  checked,
  onChange,
}: {
  label: string;
  hint?: ReactNode;
  checked: boolean;
  onChange(v: boolean): void;
}) {
  return (
    <label className="mb-4 flex cursor-pointer items-start gap-3">
      <input
        type="checkbox"
        checked={checked}
        onChange={(e) => onChange(e.target.checked)}
        className="mt-0.5 size-4 accent-indigo-600"
      />
      <span>
        <span className="block text-sm font-medium text-slate-700">{label}</span>
        {hint && <span className="block text-xs text-slate-500">{hint}</span>}
      </span>
    </label>
  );
}

/** White rounded container. */
export function Card({children, className = ''}: {children: ReactNode; className?: string}) {
  return <div className={`rounded-2xl border border-slate-200 bg-white ${className}`}>{children}</div>;
}

const TONES = {
  slate: 'bg-slate-100 text-slate-700',
  indigo: 'bg-indigo-50 text-indigo-700',
  emerald: 'bg-emerald-50 text-emerald-700',
  amber: 'bg-amber-50 text-amber-800',
  red: 'bg-red-50 text-red-700',
};

/** Small pill label. */
export function Badge({tone = 'slate', children}: {tone?: keyof typeof TONES; children: ReactNode}) {
  return <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium ${TONES[tone]}`}>{children}</span>;
}

/** Page title row with optional actions on the right. */
export function PageHeader({title, subtitle, actions}: {title: string; subtitle?: ReactNode; actions?: ReactNode}) {
  return (
    <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
      <div className="min-w-0">
        <h1 className="text-xl font-semibold text-slate-900">{title}</h1>
        {subtitle && <p className="mt-0.5 text-sm text-slate-500">{subtitle}</p>}
      </div>
      {actions && <div className="flex items-center gap-2">{actions}</div>}
    </div>
  );
}

/** Centered message for empty lists. */
export function EmptyState({title, children}: {title: string; children?: ReactNode}) {
  return (
    <div className="rounded-2xl border border-dashed border-slate-300 px-6 py-10 text-center">
      <p className="font-medium text-slate-700">{title}</p>
      {children && <div className="mt-1 text-sm text-slate-500">{children}</div>}
    </div>
  );
}

/** Muted loading line. */
export function Loading() {
  return <p className="py-6 text-center text-sm text-slate-500">加载中…</p>;
}

/** Inline alert; renders nothing without content. */
export function Notice({tone, children}: {tone: 'error' | 'info' | 'warning'; children?: ReactNode}) {
  if (!children) return null;
  const cls = {
    error: 'border-red-200 bg-red-50 text-red-700',
    info: 'border-emerald-200 bg-emerald-50 text-emerald-800',
    warning: 'border-amber-300 bg-amber-50 text-amber-900',
  }[tone];
  return (
    <div role={tone === 'error' ? 'alert' : 'status'} className={`mb-4 rounded-lg border px-3 py-2 text-sm ${cls}`}>
      {children}
    </div>
  );
}

/**
 * Modal dialog using the native `<dialog>`.
 *
 * Closes on Escape, the close button, or a click that both starts and ends on
 * the backdrop (so selecting text and releasing outside does not close it).
 * Once a field inside a `<form>` has been edited, backdrop clicks are ignored
 * and Escape / the close button ask before discarding the edits; the form's
 * own buttons still call `onClose` directly.
 */
export function Modal({
  open,
  title,
  onClose,
  children,
  wide = false,
  maximizable = false,
}: {
  open: boolean;
  title: string;
  onClose(): void;
  children: ReactNode;
  wide?: boolean;
  /** Shows a button that toggles a full-viewport layout. */
  maximizable?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [maximized, setMaximized] = useState(false);
  const dirty = useRef(false);
  const pressedBackdrop = useRef(false);
  useEffect(() => {
    const el = ref.current;
    dirty.current = false;
    if (!el) return;
    if (open && !el.open) el.showModal?.() ?? el.setAttribute('open', '');
    if (!open && el.open) el.close?.() ?? el.removeAttribute('open');
    if (!open) setMaximized(false);
  }, [open]);
  if (!open) return null;
  const markDirty = (e: SyntheticEvent) => {
    if ((e.target as HTMLElement).closest?.('form')) dirty.current = true;
  };
  const requestClose = () => {
    if (dirty.current && !confirm('放弃未保存的修改？')) return;
    onClose();
  };
  const size = maximized
    ? 'flex h-dvh max-h-none w-screen max-w-none flex-col rounded-none border-0'
    : `m-auto w-[calc(100%-2rem)] rounded-2xl border ${wide ? 'max-w-3xl' : 'max-w-lg'}`;
  const iconBtn = 'cursor-pointer rounded p-1 text-slate-500 hover:bg-slate-100 hover:text-slate-700';
  return (
    <dialog
      ref={ref}
      aria-label={title}
      data-maximized={maximized || undefined}
      onCancel={(e) => {
        e.preventDefault();
        requestClose();
      }}
      onMouseDown={(e) => {
        pressedBackdrop.current = e.target === ref.current;
      }}
      onClick={(e) => {
        const backdrop = pressedBackdrop.current && e.target === ref.current;
        pressedBackdrop.current = false;
        if (backdrop && !dirty.current) onClose();
      }}
      onInput={markDirty}
      onChange={markDirty}
      className={`border-slate-200 bg-white p-0 shadow-xl backdrop:bg-black/50 backdrop:backdrop-blur-sm ${size}`}
    >
      <div className="flex shrink-0 items-center justify-between gap-2 border-b border-slate-100 px-5 py-3">
        <h2 className="min-w-0 truncate font-semibold">{title}</h2>
        <div className="flex shrink-0 items-center gap-1">
          {maximizable && (
            <button
              type="button"
              onClick={() => setMaximized(!maximized)}
              aria-label={maximized ? '还原' : '最大化'}
              title={maximized ? '还原' : '最大化'}
              className={iconBtn}
            >
              <Icon name={maximized ? 'minimize' : 'maximize'} />
            </button>
          )}
          <button type="button" onClick={requestClose} aria-label="关闭" title="关闭" className={iconBtn}>
            <Icon name="close" />
          </button>
        </div>
      </div>
      <div className={maximized ? 'min-h-0 flex-1 overflow-y-auto px-5 py-4 sm:px-8' : 'max-h-[75dvh] overflow-y-auto px-5 py-4'}>
        {maximized ? <div className="mx-auto h-full max-w-5xl">{children}</div> : children}
      </div>
    </dialog>
  );
}

/**
 * Pill-shaped tab switch for filter bars (e.g. 市场 / 我的).
 * @param props.options The tabs, in order.
 * @param props.value The selected tab id.
 * @param props.onChange Called with the clicked tab id.
 * @param props.label Accessible name of the tab list.
 */
export function Segmented<T extends string>({
  options,
  value,
  onChange,
  label,
}: {
  options: readonly {id: T; label: ReactNode}[];
  value: T;
  onChange(next: T): void;
  label: string;
}) {
  return (
    <div role="tablist" aria-label={label} className="inline-flex max-w-full shrink-0 overflow-x-auto rounded-full bg-slate-100 p-1">
      {options.map((o) => {
        const on = o.id === value;
        return (
          <button
            key={o.id}
            type="button"
            role="tab"
            aria-selected={on}
            onClick={() => onChange(o.id)}
            className={`shrink-0 cursor-pointer rounded-full px-3 py-1.5 text-sm whitespace-nowrap transition sm:px-4 ${
              on ? 'bg-white font-medium text-slate-900 shadow-sm' : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            {o.label}
          </button>
        );
      })}
    </div>
  );
}

/**
 * Rounded search box with a leading magnifier icon.
 * @param props.label Accessible name; also the default placeholder.
 * @param props.className Extra classes for the outer wrapper (width, flex).
 */
export function SearchField({
  label,
  className = '',
  ...props
}: {label: string; className?: string} & Omit<InputHTMLAttributes<HTMLInputElement>, 'type' | 'className'>) {
  return (
    <label
      className={`flex min-w-0 items-center gap-2 rounded-full border border-slate-200 bg-slate-100 px-3.5 py-2 text-slate-500 transition focus-within:border-slate-300 focus-within:bg-white focus-within:ring-2 focus-within:ring-slate-200 ${className}`}
    >
      <Icon name="search" size={16} className="shrink-0" />
      <input
        type="search"
        aria-label={label}
        placeholder={label}
        {...props}
        className="min-w-0 flex-1 bg-transparent text-base text-slate-900 outline-none placeholder:text-slate-500 sm:text-sm"
      />
    </label>
  );
}

/**
 * Compact pill dropdown for filter bars and inline choices, with a custom chevron.
 * @param props.className Extra classes for the wrapper.
 */
export function PillSelect({
  className = '',
  children,
  ...props
}: {className?: string} & Omit<SelectHTMLAttributes<HTMLSelectElement>, 'className'>) {
  return (
    <span className={`relative inline-flex shrink-0 ${className}`}>
      <select
        {...props}
        className="w-full cursor-pointer appearance-none rounded-full border border-slate-200 bg-slate-100 py-2 pr-9 pl-3.5 text-base text-slate-900 outline-none transition hover:border-slate-300 focus:border-slate-400 focus:bg-white focus:ring-2 focus:ring-slate-200 disabled:cursor-not-allowed disabled:opacity-60 sm:text-sm"
      >
        {children}
      </select>
      <Icon
        name="chevron"
        size={14}
        className="pointer-events-none absolute top-1/2 right-3 -translate-y-1/2 rotate-90 text-slate-500"
      />
    </span>
  );
}
