/**
 * @fileoverview Centered card layout and form controls shared by auth pages.
 */
import type {InputHTMLAttributes, ReactNode} from 'react';

/** Full-height centered card with the product title. */
export function AuthCard({title, children}: {title: string; children: ReactNode}) {
  return (
    <main className="flex min-h-dvh items-center justify-center bg-slate-50 px-4 py-10 text-slate-900">
      <div className="w-full max-w-sm">
        <p className="mb-6 flex flex-col items-center gap-2 text-center text-sm font-semibold tracking-wide text-indigo-600">
          <img src="/logo-mark.png" alt="" width={48} height={48} className="h-12 w-12" />
          team-bot
        </p>
        <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
          <h1 className="mb-5 text-xl font-semibold">{title}</h1>
          {children}
        </section>
      </div>
    </main>
  );
}

/** Labeled text input. */
export function Field({label, ...props}: {label: string} & InputHTMLAttributes<HTMLInputElement>) {
  return (
    <label className="mb-4 block text-sm">
      <span className="mb-1 block font-medium text-slate-700">{label}</span>
      <input
        {...props}
        className="block w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-base outline-none focus:border-slate-400 focus:ring-2 focus:ring-slate-200"
      />
    </label>
  );
}

/** Primary submit button with a busy state. */
export function SubmitButton({busy, children}: {busy: boolean; children: ReactNode}) {
  return (
    <button
      type="submit"
      disabled={busy}
      className="w-full cursor-pointer rounded-full bg-indigo-600 px-4 py-2.5 font-medium text-white transition hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-60"
    >
      {busy ? '请稍候…' : children}
    </button>
  );
}

/** Inline alert; renders nothing without a message. */
export function Alert({tone, children}: {tone: 'error' | 'info'; children?: ReactNode}) {
  if (!children) return null;
  const cls =
    tone === 'error'
      ? 'border-red-200 bg-red-50 text-red-700'
      : 'border-emerald-200 bg-emerald-50 text-emerald-800';
  return (
    <p role={tone === 'error' ? 'alert' : 'status'} className={`mb-4 rounded-lg border px-3 py-2 text-sm ${cls}`}>
      {children}
    </p>
  );
}
