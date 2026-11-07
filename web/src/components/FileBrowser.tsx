/**
 * @fileoverview File tree plus a plain-text editor, shared by the extension
 * detail page and the skill-creator draft review.
 */
import {useEffect, useState} from 'react';
import type {FormEvent} from 'react';

import type {FileContent, FileEntry} from '../types';
import {Icon} from './icons';
import {Markdown} from './Markdown';
import {Button, Notice} from './ui';

/** Manifest files that open first and cannot be deleted. */
const MANIFESTS = ['SKILL.md', '.claude-plugin/plugin.json'];

/** Picks the file to open first: the manifest, else the first file. */
function firstPath(files: FileEntry[]): string | null {
  return MANIFESTS.find((m) => files.some((f) => f.path === m)) ?? files[0]?.path ?? null;
}

function formatSize(bytes: number): string {
  return bytes < 1024 ? `${bytes} B` : `${(bytes / 1024).toFixed(1)} KB`;
}

/** Strips YAML frontmatter so the Markdown preview shows only the body. */
function stripFrontmatter(text: string): string {
  return text.replace(/^---\n[\s\S]*?\n---\n?/, '');
}

/**
 * Browses and (optionally) edits a folder of files.
 * @param props.files Files in the folder.
 * @param props.load Reads one file.
 * @param props.save Writes one file; omit for read-only.
 * @param props.remove Deletes one file; omit to hide delete.
 * @param props.onChanged Called after a save or delete so the parent reloads.
 */
export function FileBrowser({
  files,
  load,
  save,
  remove,
  onChanged,
}: {
  files: FileEntry[];
  load(path: string): Promise<FileContent>;
  save?(path: string, content: string): Promise<void>;
  remove?(path: string): Promise<void>;
  onChanged?(): void;
}) {
  const [path, setPath] = useState<string | null>(() => firstPath(files));
  const [file, setFile] = useState<FileContent | null>(null);
  const [text, setText] = useState('');
  const [preview, setPreview] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [newPath, setNewPath] = useState<string | null>(null);
  const editable = Boolean(save);
  const dirty = file !== null && file.content !== null && text !== file.content;

  useEffect(() => {
    if (path === null) return;
    let live = true;
    setError(null);
    setSaved(false);
    load(path).then(
      (f) => {
        if (!live) return;
        setFile(f);
        setText(f.content ?? '');
      },
      (e: Error) => live && (setFile(null), setError(e.message)),
    );
    return () => {
      live = false;
    };
    // `load` is a new closure on every parent render; reload only on path change.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path]);

  function open(next: string) {
    if (next === path) return;
    if (dirty && !confirm('当前文件有未保存的修改，确定切换？')) return;
    setPreview(false);
    setPath(next);
  }

  async function run(fn: () => Promise<void>) {
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      await fn();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const onSave = () =>
    run(async () => {
      if (!save || path === null) return;
      await save(path, text);
      setFile({path, content: text});
      setSaved(true);
      onChanged?.();
    });

  const onDelete = () =>
    run(async () => {
      if (!remove || path === null || !confirm(`删除文件 ${path}？`)) return;
      await remove(path);
      setFile(null);
      setPath(firstPath(files.filter((f) => f.path !== path)));
      onChanged?.();
    });

  function onCreate(e: FormEvent) {
    e.preventDefault();
    const target = (newPath ?? '').trim().replace(/^\/+/, '');
    if (!target || !save) return;
    void run(async () => {
      await save(target, '');
      setNewPath(null);
      onChanged?.();
      setPath(target);
    });
  }

  const isMarkdown = path?.toLowerCase().endsWith('.md') ?? false;

  return (
    <div className="grid gap-3 lg:grid-cols-[240px_minmax(0,1fr)]">
      <nav aria-label="文件" className="min-w-0">
        <ul className="max-h-48 overflow-y-auto rounded-xl border border-slate-200 bg-white p-1 lg:max-h-[60vh]">
          {files.map((f) => (
            <li key={f.path}>
              <button
                type="button"
                onClick={() => open(f.path)}
                aria-current={f.path === path ? 'true' : undefined}
                className={`flex w-full cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 text-left text-sm ${
                  f.path === path ? 'bg-slate-100 font-medium text-slate-900' : 'text-slate-700 hover:bg-slate-50'
                }`}
              >
                <Icon name="file" size={14} className="shrink-0 text-slate-500" />
                <span className="min-w-0 flex-1 truncate font-mono text-xs">{f.path}</span>
                <span className="shrink-0 text-xs text-slate-500">{formatSize(f.size)}</span>
              </button>
            </li>
          ))}
        </ul>
        {editable &&
          (newPath === null ? (
            <Button size="sm" variant="ghost" className="mt-2" onClick={() => setNewPath('')}>
              <Icon name="plus" size={14} />
              新建文件
            </Button>
          ) : (
            <form onSubmit={onCreate} className="mt-2 flex gap-1">
              <input
                autoFocus
                aria-label="新文件路径"
                placeholder="references/notes.md"
                value={newPath}
                onChange={(e) => setNewPath(e.target.value)}
                className="min-w-0 flex-1 rounded-lg border border-slate-300 px-2 py-1 font-mono text-base sm:text-xs"
              />
              <Button size="sm" type="submit" variant="primary" disabled={busy}>
                创建
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setNewPath(null)}>
                取消
              </Button>
            </form>
          ))}
      </nav>
      <div className="min-w-0">
        <div className="mb-2 flex flex-wrap items-center gap-2">
          <span className="min-w-0 flex-1 truncate font-mono text-sm text-slate-700">{path ?? '没有文件'}</span>
          {isMarkdown && file?.content != null && (
            <Button size="sm" variant="ghost" onClick={() => setPreview(!preview)}>
              {preview ? '编辑' : '预览'}
            </Button>
          )}
          {editable && remove && path && !MANIFESTS.includes(path) && (
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => void onDelete()}>
              删除
            </Button>
          )}
          {editable && file?.content != null && (
            <Button size="sm" variant="primary" disabled={busy || !dirty} onClick={() => void onSave()}>
              保存文件
            </Button>
          )}
        </div>
        <Notice tone="error">{error}</Notice>
        {saved && !dirty && <p className="mb-2 text-xs text-emerald-700">已保存</p>}
        {file === null ? null : file.content === null ? (
          <p className="rounded-xl border border-dashed border-slate-300 p-6 text-center text-sm text-slate-500">
            二进制文件，无法预览。
          </p>
        ) : preview ? (
          <div className="rounded-xl border border-slate-200 bg-white p-4">
            <Markdown>{stripFrontmatter(text) || '_（空）_'}</Markdown>
          </div>
        ) : (
          <textarea
            aria-label={`文件内容 ${path}`}
            value={text}
            readOnly={!editable}
            spellCheck={false}
            onChange={(e) => setText(e.target.value)}
            className="block h-[55vh] w-full resize-y rounded-xl border border-slate-300 bg-white p-3 font-mono text-base leading-relaxed text-slate-900 outline-none focus:border-slate-400 focus:ring-2 focus:ring-slate-200 sm:text-xs"
          />
        )}
      </div>
    </div>
  );
}
