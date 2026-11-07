/**
 * @fileoverview Editor for danger-rule overrides, shared by bots and projects.
 */
import {useApi} from '../hooks';
import type {DangerConfig, DangerRule} from '../types';
import {Icon} from './icons';
import {Button, Toggle} from './ui';

type Extra = NonNullable<DangerConfig['extra']>[number];

/** Normalised overrides with both lists present. */
export interface DangerValue {
  disabled: string[];
  extra: Extra[];
}

/** Fills in missing lists of a stored config. */
export function toDangerValue(config: DangerConfig | Record<string, unknown> | null | undefined): DangerValue {
  const c = (config ?? {}) as DangerConfig;
  return {disabled: c.disabled ?? [], extra: c.extra ?? []};
}

/** Drops empty custom rules before saving. */
export function toDangerConfig(value: DangerValue): DangerConfig {
  return {disabled: value.disabled, extra: value.extra.filter((x) => x.pattern.trim())};
}

/**
 * Toggles for built-in rules plus a list of custom rules.
 * @param value Current overrides.
 * @param onChange Receives the updated overrides.
 */
export function DangerRulesEditor({value, onChange}: {value: DangerValue; onChange(v: DangerValue): void}) {
  const rules = useApi<DangerRule[]>('/api/bots/danger-rules');
  const {disabled, extra} = value;
  const setExtra = (next: Extra[]) => onChange({...value, extra: next});
  const patch = (i: number, p: Partial<Extra>) => setExtra(extra.map((y, j) => (j === i ? {...y, ...p} : y)));

  return (
    <>
      <ul className="mb-4 grid gap-x-6 sm:grid-cols-2">
        {(rules.data ?? []).map((r) => (
          <li key={r.id}>
            <Toggle
              label={r.label}
              hint={r.description}
              checked={!disabled.includes(r.id)}
              onChange={(on) =>
                onChange({...value, disabled: on ? disabled.filter((x) => x !== r.id) : [...disabled, r.id]})
              }
            />
          </li>
        ))}
      </ul>
      <p className="mb-2 text-sm font-medium text-slate-700">自定义规则</p>
      <ul className="space-y-2">
        {extra.map((x, i) => (
          <li key={i} className="flex flex-wrap gap-2">
            <input
              aria-label="规则名称"
              placeholder="名称"
              value={x.label}
              onChange={(e) => patch(i, {label: e.target.value})}
              className="w-28 rounded-lg border border-slate-300 px-2.5 py-1.5 text-base sm:text-sm"
            />
            <select
              aria-label="规则类型"
              value={x.kind}
              onChange={(e) => patch(i, {kind: e.target.value as Extra['kind']})}
              className="cursor-pointer rounded-lg border border-slate-300 px-2 py-1.5 text-base sm:text-sm"
            >
              <option value="shell">命令（正则）</option>
              <option value="path">路径（glob）</option>
              <option value="mcp">MCP 工具名</option>
            </select>
            <input
              aria-label="匹配模式"
              placeholder="例如 kubectl\s+delete"
              value={x.pattern}
              onChange={(e) => patch(i, {pattern: e.target.value})}
              className="min-w-0 flex-1 rounded-lg border border-slate-300 px-2.5 py-1.5 font-mono text-base sm:text-sm"
            />
            <Button size="sm" variant="ghost" aria-label="删除规则" onClick={() => setExtra(extra.filter((_, j) => j !== i))}>
              <Icon name="close" size={14} />
            </Button>
          </li>
        ))}
      </ul>
      <Button size="sm" className="mt-2" onClick={() => setExtra([...extra, {label: '', kind: 'shell', pattern: ''}])}>
        <Icon name="plus" size={14} />
        添加规则
      </Button>
    </>
  );
}
