/**
 * @fileoverview Code-aware LaTeX delimiter normalization and currency-safe
 * single-dollar handling for Markdown rendering with remark-math + rehype-katex.
 *
 * Handles:
 * - Preserves fenced code blocks (` ``` ` / `~~~`) and inline backtick spans verbatim.
 * - Normalizes `\[ ... \]` and standalone single-line `$$ ... $$` to multiline
 *   `$$\n...\n$$` so remark-math v6 renders them in KaTeX display mode (`katex-display`).
 * - Normalizes `\( ... \)` to `$ ... $` inline math.
 * - Escapes currency/non-math single `$` (e.g. `$100 to $200`, `$5.11→$8.50`,
 *   `$8/M 输入、$24/M 输出`, `$100 ($H=8$)`) using Pandoc's `tex_math_dollars`
 *   rules so real LaTeX like `$A_t = [a_t, \dots, a_{t+H-1}]$` and `（$H=8$）`
 *   renders cleanly without corrupting ordinary dollar amounts.
 */

const FENCE_OPEN_RE = /^[ \t]{0,3}(`{3,}|~{3,})/;
const CJK_PUNCT_RE = /[，。、；：！？（）【】「」『』《》]/;
const LATEX_TEXT_CMD_RE = /\\(?:text|mathrm|mathbf|mathit|mathsf|mathtt|operatorname|mbox|textbf|textit)\{[^{}]*\}/g;

function isValidInlineDollarMath(chunk: string, open: number, close: number): boolean {
  if (close <= open + 1) return false;
  const inner = chunk.slice(open + 1, close);
  // Pandoc tex_math_dollars: no whitespace immediately inside either `$`.
  if (/^\s|\s$/.test(inner)) return false;
  // Closing `$` immediately followed by a digit indicates another currency amount
  // (e.g. `$5.11→$8.50`, `$200/$400`, `$8/M 输入、$24/M 输出`).
  if (close + 1 < chunk.length && /[0-9]/.test(chunk[close + 1])) return false;
  // Unclosed opening bracket immediately before `$` indicates a following parenthesized
  // math span after a currency figure (e.g. `Budget $100 ($H=8$)`).
  if (/(?:^|[^\\])[([（【]$/.test(inner)) return false;
  // Unescaped double quotes belong to shell/code snippets (e.g. `"$FOO" ... "$BAR"`), not LaTeX.
  if (/(?:^|[^\\])"/.test(inner)) return false;
  // Bare CJK sentence punctuation outside `\text{...}` indicates prose between a
  // currency figure and an inline formula (e.g. `预算$100，设$H=8$`).
  const stripped = inner.replace(LATEX_TEXT_CMD_RE, '');
  if (CJK_PUNCT_RE.test(stripped)) return false;
  return true;
}

function findInlineDollarClose(chunk: string, start: number): number {
  let j = start;
  while (j < chunk.length) {
    const ch = chunk[j];
    if (ch === '\\') {
      j += 2;
      continue;
    }
    // Single-dollar inline math stays on one line (multi-line math uses `$$...$$` or `\[...\]`).
    if (ch === '\n') return -1;
    // Never cross into an inline code span (e.g. `` `$0` vs `$200` ``).
    if (ch === '`') return -1;
    if (ch === '$') {
      // Stop if we hit a `$$` display delimiter instead of a single `$`.
      if (chunk[j + 1] === '$') return -1;
      return j;
    }
    j += 1;
  }
  return -1;
}

function findDoubleDollarClose(chunk: string, start: number): number {
  let j = start;
  while (j < chunk.length - 1) {
    if (chunk[j] === '\\') {
      j += 2;
      continue;
    }
    if (chunk[j] === '$' && chunk[j + 1] === '$') {
      return j;
    }
    j += 1;
  }
  return -1;
}

function findEscapedClose(chunk: string, start: number, closeChar: ')' | ']', allowBlankLines: boolean): number {
  let j = start;
  while (j < chunk.length - 1) {
    const ch = chunk[j];
    if (!allowBlankLines && ch === '\n' && chunk[j + 1] === '\n') return -1;
    if (ch === '`') return -1;
    if (ch === '\\') {
      if (chunk[j + 1] === closeChar) return j;
      j += 2;
      continue;
    }
    j += 1;
  }
  return -1;
}

function formatDisplayBlock(chunk: string, start: number, end: number, rawInner: string): string {
  const inner = rawInner.trim();
  if (!inner) return chunk.slice(start, end);

  const lineStart = chunk.lastIndexOf('\n', start - 1) + 1;
  const linePrefix = chunk.slice(lineStart, start);
  const nextNl = chunk.indexOf('\n', end);
  const lineSuffix = chunk.slice(end, nextNl === -1 ? chunk.length : nextNl);
  const standalone = /^[ \t>]*$/.test(linePrefix) && /^[ \t]*$/.test(lineSuffix);

  if (standalone) {
    // Preserve blockquote prefix (e.g. `> `) or shallow list indentation (<= 3 spaces).
    const contPrefix = linePrefix.includes('>')
      ? linePrefix
      : linePrefix.length <= 3
        ? linePrefix
        : '';
    const indentedInner = contPrefix ? inner.replace(/\n/g, `\n${contPrefix}`) : inner;
    return `$$\n${contPrefix}${indentedInner}\n${contPrefix}$$`;
  }

  // Inline `\[...\]` after text on the same line: break onto its own display block.
  const bqMatch = /^[ \t]*(?:>[ \t]?)+/.exec(linePrefix);
  const bq = bqMatch ? bqMatch[0] : '';
  const indentedInner = bq ? inner.replace(/\n/g, `\n${bq}`) : inner;
  const lead = bq ? `\n${bq}\n${bq}` : '\n\n';
  const trail = bq ? `\n${bq}\n${bq}` : '\n\n';
  return `${lead}$$\n${bq}${indentedInner}\n${bq}$$${trail}`;
}

function processTextChunk(chunk: string): string {
  let out = '';
  let i = 0;

  while (i < chunk.length) {
    const ch = chunk[i];

    // Preserve inline backtick code spans verbatim (CommonMark matching backtick count).
    if (ch === '`') {
      let ticks = 1;
      while (chunk[i + ticks] === '`') ticks += 1;
      const opener = chunk.slice(i, i + ticks);
      let j = i + ticks;
      let close = -1;
      while (j < chunk.length) {
        if (chunk[j] === '\n' && chunk[j + 1] === '\n') break;
        if (chunk[j] === '`') {
          let run = 1;
          while (chunk[j + run] === '`') run += 1;
          if (run === ticks) {
            close = j + run;
            break;
          }
          j += run;
          continue;
        }
        j += 1;
      }
      if (close !== -1) {
        out += chunk.slice(i, close);
        i = close;
      } else {
        out += opener;
        i += ticks;
      }
      continue;
    }

    // Backslash-prefixed constructs: `\\`, `\$`, `\[...\]`, `\(...\)`.
    if (ch === '\\' && i + 1 < chunk.length) {
      const next = chunk[i + 1];
      if (next === '\\' || next === '$') {
        out += chunk.slice(i, i + 2);
        i += 2;
        continue;
      }
      if (next === '[' && !(i > 0 && /['"]/.test(chunk[i - 1]))) {
        const close = findEscapedClose(chunk, i + 2, ']', true);
        if (close !== -1) {
          const rawInner = chunk.slice(i + 2, close);
          if (rawInner.trim()) {
            out += formatDisplayBlock(chunk, i, close + 2, rawInner);
            i = close + 2;
            continue;
          }
        }
        out += '\\[';
        i += 2;
        continue;
      }
      if (next === '(' && !(i > 0 && /['"]/.test(chunk[i - 1]))) {
        const close = findEscapedClose(chunk, i + 2, ')', false);
        if (close !== -1) {
          const inner = chunk.slice(i + 2, close).trim().replace(/\n+/g, ' ');
          if (inner) {
            out += `$${inner}$`;
            i = close + 2;
            continue;
          }
        }
        out += '\\(';
        i += 2;
        continue;
      }
      out += ch;
      i += 1;
      continue;
    }

    // Display math `$$ ... $$` (skip `$$$`+ runs as literal).
    if (ch === '$' && chunk[i + 1] === '$') {
      if (chunk[i + 2] === '$') {
        let run = 2;
        while (chunk[i + run] === '$') run += 1;
        out += chunk.slice(i, i + run);
        i += run;
        continue;
      }
      const close = findDoubleDollarClose(chunk, i + 2);
      if (close !== -1) {
        const rawInner = chunk.slice(i + 2, close);
        const lineStart = chunk.lastIndexOf('\n', i - 1) + 1;
        const linePrefix = chunk.slice(lineStart, i);
        const nextNl = chunk.indexOf('\n', close + 2);
        const lineSuffix = chunk.slice(close + 2, nextNl === -1 ? chunk.length : nextNl);
        const standalone = /^[ \t>]*$/.test(linePrefix) && /^[ \t]*$/.test(lineSuffix);
        if (standalone && !rawInner.includes('\n') && rawInner.trim()) {
          // Promote standalone single-line `$$...$$` to multiline `$$\n...\n$$`
          // so remark-math v6 emits display math instead of inline math.
          out += formatDisplayBlock(chunk, i, close + 2, rawInner);
        } else {
          out += chunk.slice(i, close + 2);
        }
        i = close + 2;
      } else {
        out += '$$';
        i += 2;
      }
      continue;
    }

    // Single-dollar inline math `$ ... $` vs currency `$100`.
    if (ch === '$') {
      if (i + 1 < chunk.length && !/[\s$]/.test(chunk[i + 1])) {
        const close = findInlineDollarClose(chunk, i + 1);
        if (close !== -1 && isValidInlineDollarMath(chunk, i, close)) {
          out += chunk.slice(i, close + 1);
          i = close + 1;
          continue;
        }
      }
      // Escape non-math `$` so remark-math leaves currency and shell variables intact.
      out += '\\$';
      i += 1;
      continue;
    }

    out += ch;
    i += 1;
  }

  return out;
}

/**
 * Normalizes LaTeX math delimiters and escapes non-math currency dollar signs
 * outside fenced code blocks and inline code spans.
 */
export function preprocessMath(source: string): string {
  if (!source.includes('$') && !source.includes('\\(') && !source.includes('\\[')) {
    return source;
  }

  const lines = source.split('\n');
  const out: string[] = [];
  let textBuf: string[] = [];
  let fenceChar = '';
  let fenceLen = 0;

  const flushText = () => {
    if (textBuf.length === 0) return;
    out.push(processTextChunk(textBuf.join('\n')));
    textBuf = [];
  };

  for (const line of lines) {
    if (fenceChar) {
      out.push(line);
      const closeRe = new RegExp(`^[ \\t]{0,3}${fenceChar}{${fenceLen},}[ \\t]*$`);
      if (closeRe.test(line)) {
        fenceChar = '';
        fenceLen = 0;
      }
      continue;
    }
    const open = FENCE_OPEN_RE.exec(line);
    if (open) {
      flushText();
      fenceChar = open[1][0];
      fenceLen = open[1].length;
      out.push(line);
      continue;
    }
    textBuf.push(line);
  }
  flushText();

  return out.join('\n');
}
