/**
 * @fileoverview GitHub-flavored Markdown rendering with app typography.
 */
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';

/** Renders untrusted Markdown safely (raw HTML is not interpreted). */
export function Markdown({children}: {children: string}) {
  return (
    <div className="md">
      <ReactMarkdown remarkPlugins={[remarkGfm]}>{children}</ReactMarkdown>
    </div>
  );
}
