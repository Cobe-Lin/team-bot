/**
 * @fileoverview Picks env vars to bind, either one by one or as whole groups.
 */
import type {ReactNode} from 'react';

import {Badge} from './ui';
import type {EnvVar} from '../types';

/** Distinct non-empty group names of `vars`, sorted. */
export function envGroupsOf(vars: EnvVar[]): string[] {
  return [...new Set(vars.map((v) => v.group).filter(Boolean))].sort((a, b) => a.localeCompare(b));
}

/**
 * Checklist of variables folded by group.
 *
 * A checked group binds every variable in it, including ones added to the
 * group later, so its members show as checked and locked.
 */
export function EnvBindingPicker({
  vars,
  ids,
  groups,
  onChange,
  empty,
}: {
  /** Candidate variables, all from one owner and scope. */
  vars: EnvVar[];
  ids: number[];
  groups: string[];
  onChange(next: {ids: number[]; groups: string[]}): void;
  empty: ReactNode;
}) {
  if (vars.length === 0) return <p className="text-sm text-slate-500">{empty}</p>;
  const names = [...new Set([...envGroupsOf(vars), ...groups])].sort((a, b) => a.localeCompare(b));
  const loose = vars.filter((v) => !v.group);
  const toggleId = (id: number, on: boolean) =>
    onChange({ids: on ? [...ids, id] : ids.filter((i) => i !== id), groups});
  const toggleGroup = (g: string, on: boolean) =>
    onChange({ids, groups: on ? [...groups, g] : groups.filter((x) => x !== g)});

  const varRow = (v: EnvVar, locked: boolean, indent: boolean) => (
    <li key={v.id}>
      <label
        className={`flex items-center gap-3 py-2 pr-3 ${indent ? 'pl-9' : 'pl-3'} ${locked ? 'cursor-default' : 'cursor-pointer hover:bg-slate-50'}`}
      >
        <input
          type="checkbox"
          className="size-4 accent-indigo-600"
          checked={locked || ids.includes(v.id)}
          disabled={locked}
          onChange={(e) => toggleId(v.id, e.target.checked)}
        />
        <span className="flex min-w-0 flex-1 flex-wrap items-center gap-2 text-sm">
          <code className="font-medium text-slate-900">{v.name}</code>
          {v.sensitive && <Badge tone="amber">敏感</Badge>}
          {locked && <span className="text-xs text-slate-500">随组</span>}
        </span>
      </label>
    </li>
  );

  return (
    <ul className="max-h-80 divide-y divide-slate-100 overflow-y-auto rounded-lg border border-slate-200">
      {names.map((g) => {
        const on = groups.includes(g);
        const members = vars.filter((v) => v.group === g);
        return (
          <li key={`g:${g}`}>
            <label className="flex cursor-pointer items-center gap-3 bg-slate-50 px-3 py-2 hover:bg-slate-100">
              <input
                type="checkbox"
                className="size-4 accent-indigo-600"
                checked={on}
                aria-label={`整组绑定 ${g}`}
                onChange={(e) => toggleGroup(g, e.target.checked)}
              />
              <span className="min-w-0 flex-1 truncate text-sm font-medium text-slate-900">{g}</span>
              <span className="shrink-0 text-xs text-slate-600">
                {members.length ? `整组 · ${members.length} 个` : '组内暂无变量'}
              </span>
            </label>
            <ul className="divide-y divide-slate-100">{members.map((v) => varRow(v, on, true))}</ul>
          </li>
        );
      })}
      {loose.map((v) => varRow(v, false, false))}
    </ul>
  );
}
