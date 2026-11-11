/**
 * @fileoverview GitHub-flavored Markdown rendering with app typography.
 *
 * Fenced ```openui-lang blocks in bot replies render as charts, tables and
 * metric cards (see src/openui); everything else is plain Markdown.
 */
import {Children, isValidElement, lazy, Suspense, type ReactElement} from 'react';
import ReactMarkdown from 'react-markdown';
import type {Components, Options} from 'react-markdown';
import remarkGfm from 'remark-gfm';

import {OpenUISource} from '../openui/OpenUISource';
import {FENCES} from '../openui/spec';
import {ImagePreview} from './ImagePreview';

const OpenUIBlock = lazy(() => import('../openui/OpenUIBlock'));

const FENCE = new RegExp(`(^|\\s)language-(${FENCES.join('|')})(\\s|$)`);

/** Whether `text` holds a block that renders as OpenUI, so the reply can use the full width. */
export function hasOpenUI(text: string): boolean {
  return FENCES.some((f) => text.includes('```' + f));
}

/** The OpenUI source of a `<pre>`'s code child, or null for ordinary code. */
function openUISource(children: React.ReactNode): string | null {
  const only = Children.toArray(children);
  const code = only.length === 1 && isValidElement(only[0]) ? (only[0] as ReactElement<{className?: string; children?: unknown}>) : null;
  if (!code || !FENCE.test(code.props.className ?? '')) return null;
  return String(code.props.children ?? '').replace(/\n$/, '');
}

function components(streaming: boolean): Components {
  return {
    // Cap image size so a large picture does not take over the reply; click to enlarge.
    img: ({src, alt}) =>
      typeof src === 'string' && src ? <ImagePreview src={src} alt={alt ?? ''} className="max-h-80" /> : null,
    pre: ({children, node: _node, ...rest}) => {
      const source = openUISource(children);
      if (source === null) return <pre {...rest}>{children}</pre>;
      return (
        <Suspense fallback={<OpenUISource source={source} />}>
          <OpenUIBlock source={source} streaming={streaming} />
        </Suspense>
      );
    },
  };
}

const settled = components(false);
const live = components(true);

/**
 * GFM, but only `~~text~~` strikes through: Chinese replies write ranges as
 * `3~5 天`, and a single tilde would cross out everything between two of them.
 */
const GFM: Options['remarkPlugins'] = [[remarkGfm, {singleTilde: false}]];

/**
 * Renders untrusted Markdown safely (raw HTML is not interpreted).
 *
 * @param streaming The text is still arriving, so OpenUI blocks may be incomplete.
 */
export function Markdown({children, streaming = false}: {children: string; streaming?: boolean}) {
  return (
    <div className="md">
      <ReactMarkdown remarkPlugins={GFM} components={streaming ? live : settled}>
        {children}
      </ReactMarkdown>
    </div>
  );
}
