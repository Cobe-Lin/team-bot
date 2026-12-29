/**
 * @fileoverview GitHub-flavored Markdown rendering with app typography.
 *
 * Fenced ```openui-lang blocks in bot replies render as charts, tables and
 * metric cards (see src/openui); fenced code blocks get a compact language bar
 * with one-click copy.
 */
import {Children, isValidElement, lazy, memo, Suspense, useEffect, useMemo, useRef, useState, type ReactElement} from 'react';
import 'katex/dist/katex.min.css';
import ReactMarkdown from 'react-markdown';
import type {Components, Options} from 'react-markdown';
import rehypeKatex from 'rehype-katex';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';

import {copyText} from '../clipboard';
import {OpenUISource} from '../openui/OpenUISource';
import {FENCES} from '../openui/spec';
import {Icon} from './icons';
import {ImagePreview} from './ImagePreview';
import {preprocessMath} from './markdownMath';

const OpenUIBlock = lazy(() => import('../openui/OpenUIBlock'));

const FENCE = new RegExp(`(^|\\s)language-(${FENCES.join('|')})(\\s|$)`);
const LANG_RE = /(?:^|\s)language-([^\s]+)/;

/** Whether `text` holds a block that renders as OpenUI, so the reply can use the full width. */
export function hasOpenUI(text: string): boolean {
  return FENCES.some((f) => text.includes('```' + f));
}

function codeChild(children: React.ReactNode): {className: string; text: string} | null {
  const only = Children.toArray(children);
  const code = only.length === 1 && isValidElement(only[0])
    ? (only[0] as ReactElement<{className?: string; children?: unknown}>)
    : null;
  if (!code) return null;
  return {
    className: code.props.className ?? '',
    text: String(code.props.children ?? '').replace(/\n$/, ''),
  };
}

/** The OpenUI source of a `<pre>`'s code child, or null for ordinary code. */
function openUISource(children: React.ReactNode): string | null {
  const info = codeChild(children);
  if (!info || !FENCE.test(info.className)) return null;
  return info.text;
}

/** Fenced code block with language badge and one-click copy button. */
function CodeBlock({
  language,
  codeText,
  children,
  preProps,
}: {
  language: string | null;
  codeText: string;
  children: React.ReactNode;
  preProps: React.HTMLAttributes<HTMLPreElement>;
}) {
  const [copied, setCopied] = useState(false);
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);

  const copy = async () => {
    if (!(await copyText(codeText))) return;
    setCopied(true);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setCopied(false), 1500);
  };

  return (
    <div className="md-codeblock overflow-hidden rounded-xl border border-slate-200 bg-neutral-950 text-neutral-100">
      <div className="flex items-center justify-between gap-2 border-b border-white/10 bg-neutral-900/90 px-3 py-1.5 text-[11px] text-neutral-400">
        <span className="font-mono">{language ?? 'code'}</span>
        <button
          type="button"
          onClick={() => void copy()}
          aria-label={copied ? '已复制代码' : '复制代码'}
          className={`inline-flex cursor-pointer items-center gap-1 rounded px-1.5 py-0.5 transition-colors hover:bg-white/10 hover:text-white ${
            copied ? 'text-emerald-400' : ''
          }`}
        >
          <Icon name={copied ? 'check' : 'copy'} size={12} />
          <span>{copied ? '已复制' : '复制'}</span>
        </button>
      </div>
      <pre {...preProps} className="overflow-x-auto p-3 text-[13px] leading-relaxed">
        {children}
      </pre>
    </div>
  );
}

function components(streaming: boolean): Components {
  return {
    // Cap image size so a large picture does not take over the reply; click to enlarge.
    img: ({src, alt}) =>
      typeof src === 'string' && src ? <ImagePreview src={src} alt={alt ?? ''} className="max-h-80" /> : null,
    pre: ({children, node: _node, ...rest}) => {
      const source = openUISource(children);
      if (source !== null) {
        return (
          <Suspense fallback={<OpenUISource source={source} />}>
            <OpenUIBlock source={source} streaming={streaming} />
          </Suspense>
        );
      }
      const info = codeChild(children);
      if (info) {
        const lang = LANG_RE.exec(info.className)?.[1] ?? null;
        return (
          <CodeBlock language={lang} codeText={info.text} preProps={rest}>
            {children}
          </CodeBlock>
        );
      }
      return <pre {...rest}>{children}</pre>;
    },
  };
}

const settled = components(false);
const live = components(true);

const HTML_BR_ONLY = /^\s*(?:<br\s*\/?>\s*)+$/i;
const HTML_BR_TAG = /<br\s*\/?>/gi;
const BLOCK_PARENTS = new Set(['root', 'blockquote', 'listItem']);

interface MdastNode {
  type: string;
  value?: string;
  children?: MdastNode[];
}

/**
 * Safely converts standalone `<br>` / `<br/>` / `<br />` HTML nodes into real
 * Markdown line breaks (`break` nodes) while leaving inline/fenced code and all
 * other raw HTML untouched as escaped text.
 */
function remarkHtmlBr() {
  const walk = (parent: MdastNode) => {
    const children = parent.children;
    if (!Array.isArray(children)) return;
    const isBlockParent = BLOCK_PARENTS.has(parent.type);
    const next: MdastNode[] = [];
    let changed = false;
    for (const child of children) {
      if (child.type === 'html' && typeof child.value === 'string' && HTML_BR_ONLY.test(child.value)) {
        const count = child.value.match(HTML_BR_TAG)?.length ?? 1;
        const breaks: MdastNode[] = Array.from({length: count}, () => ({type: 'break'}));
        if (isBlockParent) {
          next.push({type: 'paragraph', children: breaks});
        } else {
          next.push(...breaks);
        }
        changed = true;
      } else {
        walk(child);
        next.push(child);
      }
    }
    if (changed) parent.children = next;
  };
  return (tree: MdastNode) => {
    walk(tree);
  };
}

/**
 * GFM + LaTeX math, with single-tilde strikethrough disabled (Chinese replies
 * write ranges as `3~5 天`) and `<br>` tags converted to real line breaks
 * without enabling raw HTML interpretation.
 */
const REMARK_PLUGINS: Options['remarkPlugins'] = [
  [remarkGfm, {singleTilde: false}],
  remarkMath,
  remarkHtmlBr,
];

const REHYPE_PLUGINS: Options['rehypePlugins'] = [
  [rehypeKatex, {strict: 'ignore'}],
];

/**
 * Renders untrusted Markdown safely (raw HTML is not interpreted).
 *
 * @param streaming The text is still arriving, so OpenUI blocks may be incomplete.
 * @param inverted Styled for dark user bubbles (`bg-slate-900 text-white`).
 * @param preserveBreaks Preserves single newlines inside paragraphs (Shift+Enter in chat).
 */
export const Markdown = memo(function Markdown({
  children,
  streaming = false,
  inverted = false,
  preserveBreaks = false,
}: {
  children: string;
  streaming?: boolean;
  inverted?: boolean;
  preserveBreaks?: boolean;
}) {
  const source = useMemo(() => preprocessMath(children), [children]);
  return (
    <div className={`md${inverted ? ' md-inverted' : ''}${preserveBreaks ? ' md-breaks' : ''}`}>
      <ReactMarkdown
        remarkPlugins={REMARK_PLUGINS}
        rehypePlugins={REHYPE_PLUGINS}
        components={streaming ? live : settled}
      >
        {source}
      </ReactMarkdown>
    </div>
  );
});
