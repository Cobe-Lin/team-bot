/**
 * @fileoverview Centered card layout and form controls shared by auth pages.
 */
import type {InputHTMLAttributes, ReactNode} from 'react';

import {BrandMark} from './BrandMark';

/**
 * Full-screen auth layout: always dark, over a generated horizon backdrop,
 * with the brand above a frosted card.
 */
export function AuthCard({title, children}: {title: string; children: ReactNode}) {
  return (
    <main className="theme-dark relative isolate flex min-h-dvh items-start justify-center overflow-hidden bg-black px-4 pt-[10vh] pb-10 sm:items-center sm:py-10 text-slate-900">
      <img
        src="/login-bg.jpg"
        alt=""
        aria-hidden="true"
        className="absolute inset-0 -z-10 h-full w-full object-cover object-bottom"
      />
      <div className="absolute inset-0 -z-10 bg-[radial-gradient(ellipse_at_50%_35%,rgb(0_0_0/0.55),transparent_70%)]" />
      <div className="w-full max-w-sm sm:-mt-[8vh]">
        <p className="mb-8 flex items-center justify-center gap-2.5 text-2xl font-semibold tracking-tight text-slate-900">
          <BrandMark size={34} />
          Team Bot
        </p>
        <section className="rounded-3xl border border-[rgb(255_255_255/0.1)] bg-[rgb(18_18_20/0.6)] p-6 shadow-2xl shadow-black/60 backdrop-blur-xl">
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
        className="block w-full rounded-xl border border-slate-300 bg-[rgb(255_255_255/0.04)] px-3 py-2 text-base outline-none focus:border-slate-400 focus:ring-2 focus:ring-slate-300"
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
