/**
 * @fileoverview Bidirectional conversion between ProseMirror documents (used by
 * the WYSIWYG chat composer) and standard GFM Markdown strings.
 */
import type {Mark, Node as PMNode} from '@tiptap/pm/model';

const MARK_ORDER: Record<string, number> = {
  link: 0,
  bold: 1,
  italic: 2,
  strike: 3,
  code: 4,
};

function sortMarks(marks: readonly Mark[]): Mark[] {
  return [...marks]
    .filter((m) => m.type.name in MARK_ORDER)
    .sort((a, b) => MARK_ORDER[a.type.name] - MARK_ORDER[b.type.name]);
}

function codeFenceFor(text: string): string {
  const runs = text.match(/`+/g);
  const len = runs ? Math.max(...runs.map((r) => r.length)) + 1 : 1;
  return '`'.repeat(len);
}

function formatCodeSpan(text: string): string {
  const fence = codeFenceFor(text);
  const pad = text.startsWith('`') || text.endsWith('`') || (fence.length > 1 && (text.startsWith(' ') || text.endsWith(' ')));
  return pad ? `${fence} ${text} ${fence}` : `${fence}${text}${fence}`;
}

function openMark(m: Mark): string {
  switch (m.type.name) {
    case 'link':
      return '[';
    case 'bold':
      return '**';
    case 'italic':
      return '*';
    case 'strike':
      return '~~';
    default:
      return '';
  }
}

function closeMark(m: Mark): string {
  switch (m.type.name) {
    case 'link': {
      const href = String(m.attrs.href ?? '');
      return `](${href})`;
    }
    case 'bold':
      return '**';
    case 'italic':
      return '*';
    case 'strike':
      return '~~';
    default:
      return '';
  }
}

/** Serializes inline children of a paragraph or heading into Markdown. */
function renderInline(parent: PMNode): string {
  let out = '';
  let active: Mark[] = [];

  const closeDownTo = (index: number) => {
    for (let i = active.length - 1; i >= index; i--) {
      out += closeMark(active[i]);
    }
    active = active.slice(0, index);
  };

  parent.forEach((child) => {
    if (child.type.name === 'hardBreak') {
      closeDownTo(0);
      out += '\n';
      return;
    }
    if (!child.isText || !child.text) return;

    const sorted = sortMarks(child.marks);
    const hasCode = sorted.some((m) => m.type.name === 'code');
    const outerMarks = sorted.filter((m) => m.type.name !== 'code');

    let common = 0;
    while (common < active.length && common < outerMarks.length && active[common].eq(outerMarks[common])) {
      common++;
    }
    closeDownTo(common);
    for (let i = common; i < outerMarks.length; i++) {
      out += openMark(outerMarks[i]);
      active.push(outerMarks[i]);
    }

    out += hasCode ? formatCodeSpan(child.text) : child.text;
  });

  closeDownTo(0);
  return out;
}

function indentLines(text: string, prefix: string): string {
  return text
    .split('\n')
    .map((line) => (line ? `${prefix}${line}` : line))
    .join('\n');
}

function renderListItem(item: PMNode, marker: string): string {
  const pad = ' '.repeat(marker.length);
  const parts: string[] = [];
  item.forEach((child, _offset, index) => {
    const rendered = renderBlock(child);
    if (index === 0 && child.type.name === 'paragraph') {
      const lines = rendered.split('\n');
      parts.push([`${marker}${lines[0] ?? ''}`, ...lines.slice(1).map((l) => `${pad}${l}`)].join('\n'));
    } else if (index === 0) {
      parts.push(`${marker}\n${indentLines(rendered, pad)}`);
    } else {
      parts.push(indentLines(rendered, pad));
    }
  });
  return parts.join('\n') || marker.trimEnd();
}

function renderBlock(node: PMNode): string {
  switch (node.type.name) {
    case 'paragraph':
      return renderInline(node);
    case 'heading': {
      const level = Math.min(6, Math.max(1, Number(node.attrs.level) || 1));
      return `${'#'.repeat(level)} ${renderInline(node)}`;
    }
    case 'horizontalRule':
      return '---';
    case 'codeBlock': {
      const code = node.textContent;
      const runs = code.match(/`+/g);
      const fenceLen = runs ? Math.max(3, ...runs.map((r) => r.length + 1)) : 3;
      const fence = '`'.repeat(fenceLen);
      const lang = typeof node.attrs.language === 'string' ? node.attrs.language.trim() : '';
      return `${fence}${lang}\n${code}\n${fence}`;
    }
    case 'blockquote': {
      const inner = renderBlockChildren(node);
      return inner
        .split('\n')
        .map((line) => (line ? `> ${line}` : '>'))
        .join('\n');
    }
    case 'bulletList': {
      const items: string[] = [];
      node.forEach((child) => items.push(renderListItem(child, '- ')));
      return items.join('\n');
    }
    case 'orderedList': {
      const start = Number(node.attrs.start) || 1;
      const items: string[] = [];
      node.forEach((child, _offset, idx) => items.push(renderListItem(child, `${start + idx}. `)));
      return items.join('\n');
    }
    default:
      return node.textContent;
  }
}

const NEEDS_BLANK_AFTER = new Set(['bulletList', 'orderedList', 'blockquote']);

function renderBlockChildren(parent: PMNode): string {
  const children: PMNode[] = [];
  parent.forEach((child) => children.push(child));
  while (children.length > 1) {
    const last = children[children.length - 1];
    if (last.type.name === 'paragraph' && last.childCount === 0) children.pop();
    else break;
  }
  if (children.length === 0) return '';
  if (children.length === 1 && children[0].type.name === 'paragraph' && children[0].childCount === 0) {
    return '';
  }

  let out = '';
  for (let i = 0; i < children.length; i++) {
    const cur = children[i];
    if (i > 0) {
      const prev = children[i - 1];
      out += NEEDS_BLANK_AFTER.has(prev.type.name) ? '\n\n' : '\n';
    }
    out += renderBlock(cur);
  }
  return out;
}

/**
 * Serializes a ProseMirror document into clean GFM Markdown without escaping
 * plain identifiers like `pool_size` or `@bot_name`.
 */
export function docToMarkdown(doc: PMNode): string {
  return renderBlockChildren(doc);
}

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function isSafeHref(href: string): boolean {
  const trimmed = href.trim();
  return /^(https?:\/\/|mailto:|\/|#)/i.test(trimmed);
}

/** Converts inline Markdown spans into safe HTML for ProseMirror ingestion. */
function inlineToHtml(src: string): string {
  const codeTokens: string[] = [];
  // Extract inline code spans first so markers inside code are untouched.
  const withoutCode = src.replace(/(`+)([\s\S]*?)\1/g, (_m, _ticks: string, body: string) => {
    const idx = codeTokens.length;
    const clean = body.length >= 2 && body.startsWith(' ') && body.endsWith(' ') && body.trim() ? body.slice(1, -1) : body;
    codeTokens.push(`<code>${escapeHtml(clean)}</code>`);
    return `\u0000CODE${idx}\u0000`;
  });

  let html = escapeHtml(withoutCode);

  // Links: [label](url)
  html = html.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (full, label: string, url: string) => {
    const rawUrl = url.replace(/&amp;/g, '&').replace(/&quot;/g, '"');
    if (!isSafeHref(rawUrl)) return full;
    return `<a href="${escapeHtml(rawUrl)}">${label}</a>`;
  });

  // Bold (**text**), Strikethrough (~~text~~), Italic (*text*).
  // Underscore emphasis is intentionally ignored so snake_case identifiers stay plain.
  html = html.replace(/\*\*([^\s*](?:[\s\S]*?[^\s*])?)\*\*/g, '<strong>$1</strong>');
  html = html.replace(/~~([^\s~](?:[\s\S]*?[^\s~])?)~~/g, '<s>$1</s>');
  html = html.replace(/(?<!\*)\*([^\s*](?:[^*]*?[^\s*])?)\*(?!\*)/g, '<em>$1</em>');

  return html.replace(/\u0000CODE(\d+)\u0000/g, (_m, i: string) => codeTokens[Number(i)] ?? '');
}

type ListKind = 'ul' | 'ol';

interface ListMatch {
  indent: number;
  kind: ListKind;
  start: number;
  content: string;
}

function matchListLine(line: string): ListMatch | null {
  const ul = /^(\s*)[-*+]\s+(.*)$/.exec(line);
  if (ul) return {indent: ul[1].length, kind: 'ul', start: 1, content: ul[2]};
  const ol = /^(\s*)(\d+)\.\s+(.*)$/.exec(line);
  if (ol) return {indent: ol[1].length, kind: 'ol', start: Number(ol[2]) || 1, content: ol[3]};
  return null;
}

function parseListBlock(lines: string[], startIndex: number, baseIndent: number, kind: ListKind): {html: string; next: number} {
  const first = matchListLine(lines[startIndex]);
  const startAttr = kind === 'ol' && first && first.start !== 1 ? ` start="${first.start}"` : '';
  const items: string[] = [];
  let i = startIndex;

  while (i < lines.length) {
    const m = matchListLine(lines[i]);
    if (!m || m.indent !== baseIndent || m.kind !== kind) break;
    let inner = `<p>${inlineToHtml(m.content)}</p>`;
    i++;

    // Consume nested lists indented deeper than the current item.
    while (i < lines.length) {
      const nested = matchListLine(lines[i]);
      if (nested && nested.indent > baseIndent) {
        const sub = parseListBlock(lines, i, nested.indent, nested.kind);
        inner += sub.html;
        i = sub.next;
      } else {
        break;
      }
    }
    items.push(`<li>${inner}</li>`);
  }

  return {html: `<${kind}${startAttr}>${items.join('')}</${kind}>`, next: i};
}

/**
 * Converts a GFM Markdown string into clean HTML suitable for Tiptap's
 * `StarterKit` parser (used when restoring drafts or re-editing recalled text).
 */
export function markdownToEditorHtml(markdown: string): string {
  const normalized = markdown.replace(/\r\n?/g, '\n');
  if (!normalized) return '<p></p>';

  const lines = normalized.split('\n');
  const blocks: string[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];

    // Fenced code block.
    const fence = /^(`{3,})([^\s`]*)\s*$/.exec(line);
    if (fence) {
      const marker = fence[1];
      const lang = fence[2];
      const codeLines: string[] = [];
      i++;
      while (i < lines.length && !new RegExp(`^\`${'{'} ${marker.length},}\\s*$`.replace(/\s/g, '')).test(lines[i])) {
        codeLines.push(lines[i]);
        i++;
      }
      if (i < lines.length) i++;
      const cls = lang ? ` class="language-${escapeHtml(lang)}"` : '';
      blocks.push(`<pre><code${cls}>${escapeHtml(codeLines.join('\n'))}</code></pre>`);
      continue;
    }

    // Heading (#, ##, ###).
    const heading = /^(#{1,3})\s+(.*)$/.exec(line);
    if (heading) {
      const lvl = heading[1].length;
      blocks.push(`<h${lvl}>${inlineToHtml(heading[2])}</h${lvl}>`);
      i++;
      continue;
    }

    // Horizontal rule.
    if (/^(?:---+|\*\*\*+)\s*$/.test(line)) {
      blocks.push('<hr />');
      i++;
      continue;
    }

    // Blockquote.
    if (/^>\s?/.test(line)) {
      const quoteLines: string[] = [];
      while (i < lines.length && /^>\s?/.test(lines[i])) {
        quoteLines.push(lines[i].replace(/^>\s?/, ''));
        i++;
      }
      blocks.push(`<blockquote>${markdownToEditorHtml(quoteLines.join('\n'))}</blockquote>`);
      if (i < lines.length && lines[i] === '') i++;
      continue;
    }

    // Bullet / ordered list.
    const list = matchListLine(line);
    if (list) {
      const parsed = parseListBlock(lines, i, list.indent, list.kind);
      blocks.push(parsed.html);
      i = parsed.next;
      if (i < lines.length && lines[i] === '') i++;
      continue;
    }

    // Blank line or plain paragraph.
    if (line === '') {
      blocks.push('<p></p>');
      i++;
      continue;
    }
    blocks.push(`<p>${inlineToHtml(line)}</p>`);
    i++;
  }

  return blocks.join('') || '<p></p>';
}
