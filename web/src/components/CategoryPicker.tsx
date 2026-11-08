/**
 * @fileoverview Category chips for skills and plugins, with inline creation.
 */
import {useId, useState} from 'react';
import type {KeyboardEvent} from 'react';

import {useApi} from '../hooks';
import {Icon} from './icons';

/** Category used when none is picked. */
export const DEFAULT_CATEGORY = '其他';

/** Shown when nobody has created a category yet. */
const SUGGESTIONS = ['编程', '写作', '办公', '数据分析'];

const CHIP = 'inline-flex cursor-pointer items-center gap-1 rounded-full border px-3 py-1 text-sm';

/**
 * Picks one category from those already in use, or creates a new one inline.
 * @param props.value Current category; empty means {@link DEFAULT_CATEGORY}.
 * @param props.onChange Called with the new category ('' when cleared).
 */
export function CategoryPicker({value, onChange}: {value: string; onChange(next: string): void}) {
  const existing = useApi<string[]>('/api/extensions/categories');
  const [created, setCreated] = useState<string[]>([]);
  const [draft, setDraft] = useState<string | null>(null);
  const labelId = useId();
  const used = existing.data ?? [];
  const base = used.length ? used : SUGGESTIONS;
  const options = [...new Set([...base, ...created, ...(value ? [value] : [])])];

  function add() {
    const name = (draft ?? '').trim().slice(0, 40);
    if (name) {
      if (!options.includes(name)) setCreated([...created, name]);
      onChange(name);
    }
    setDraft(null);
  }

  function onKey(e: KeyboardEvent<HTMLInputElement>) {
    if (e.key === 'Enter') {
      e.preventDefault();
      add();
    } else if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      setDraft(null);
    }
  }

  return (
    <div className="mb-4" role="group" aria-labelledby={labelId}>
      <span id={labelId} className="mb-1 block text-sm font-medium text-slate-700">
        分类
      </span>
      <div className="flex flex-wrap items-center gap-1.5">
        {options.map((c) => {
          const on = c === value;
          return (
            <button
              key={c}
              type="button"
              aria-pressed={on}
              onClick={() => onChange(on ? '' : c)}
              className={`${CHIP} ${on ? 'border-slate-900 bg-slate-900 text-white' : 'border-slate-300 bg-white text-slate-700 hover:border-slate-400'}`}
            >
              {c}
            </button>
          );
        })}
        {draft === null ? (
          <button
            type="button"
            onClick={() => setDraft('')}
            className={`${CHIP} border-dashed border-slate-400 text-slate-600 hover:border-slate-500 hover:text-slate-900`}
          >
            <Icon name="plus" size={14} />
            新建分类
          </button>
        ) : (
          <span className="inline-flex items-center gap-1">
            <input
              autoFocus
              aria-label="新分类名称"
              maxLength={40}
              placeholder="输入后回车"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={onKey}
              className="w-32 rounded-full border border-slate-400 px-3 py-1 text-base outline-none focus:ring-2 focus:ring-slate-200 sm:text-sm"
            />
            <button type="button" onClick={add} className={`${CHIP} border-slate-900 bg-slate-900 text-white`}>
              添加
            </button>
            <button type="button" aria-label="取消新建分类" onClick={() => setDraft(null)} className="cursor-pointer rounded p-1 text-slate-500 hover:text-slate-800">
              <Icon name="close" size={14} />
            </button>
          </span>
        )}
      </div>
      <p className="mt-1 text-xs text-slate-500">{value ? `已选「${value}」，再点一次取消` : `未选择时归入「${DEFAULT_CATEGORY}」`}</p>
    </div>
  );
}
