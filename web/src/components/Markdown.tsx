/**
 * @fileoverview GitHub-flavored Markdown rendering with app typography.
 */
import ReactMarkdown from 'react-markdown';
import type {Components} from 'react-markdown';
import remarkGfm from 'remark-gfm';

import {ImagePreview} from './ImagePreview';

const components: Components = {
  // Cap image size so a large picture does not take over the reply; click to enlarge.
  img: ({src, alt}) => (typeof src === 'string' && src ? <ImagePreview src={src} alt={alt ?? ''} className="max-h-80" /> : null),
};

/** Renders untrusted Markdown safely (raw HTML is not interpreted). */
export function Markdown({children}: {children: string}) {
  return (
    <div className="md">
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
        {children}
      </ReactMarkdown>
    </div>
  );
}
