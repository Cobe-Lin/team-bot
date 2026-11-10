/**
 * @fileoverview Parses pasted `.env` text into variables, in the browser only.
 */

/** A variable read from `.env` text. */
export interface DotenvItem {
  name: string;
  value: string;
  /** 1-based line the variable starts on. */
  line: number;
}

/** What {@link parseDotenv} found. */
export interface DotenvResult {
  items: DotenvItem[];
  /** Lines that are neither blank, comments nor `NAME=value`. */
  invalid: {line: number; text: string}[];
  /** Names given more than once; the last value wins. */
  repeated: string[];
}

const NAME = /^[A-Za-z_][A-Za-z0-9_]*$/;
const ESCAPES: Record<string, string> = {n: '\n', r: '\r', t: '\t', '"': '"', '\\': '\\'};

/**
 * Parses `.env` text.
 *
 * Supports `#` comments, an optional `export ` prefix, single quotes
 * (literal), double quotes (escapes, may span lines) and trailing `# comment`
 * after unquoted values. `NAME: value` (YAML style) is accepted too.
 */
export function parseDotenv(text: string): DotenvResult {
  const lines = text.replace(/\r\n?/g, '\n').split('\n');
  const found = new Map<string, DotenvItem>();
  const invalid: DotenvResult['invalid'] = [];
  const repeated = new Set<string>();
  for (let i = 0; i < lines.length; i++) {
    const raw = lines[i];
    const trimmed = raw.trim();
    if (!trimmed || trimmed.startsWith('#')) continue;
    const m = /^(?:export\s+)?([^=:\s]+)\s*[=:]\s?(.*)$/.exec(trimmed);
    if (!m || !NAME.test(m[1])) {
      invalid.push({line: i + 1, text: raw});
      continue;
    }
    const name = m[1];
    const start = i;
    let rest = m[2].trim();
    let value: string;
    if (rest.startsWith('"')) {
      let body = rest.slice(1);
      let close = closingQuote(body);
      while (close < 0 && i + 1 < lines.length) {
        i += 1;
        body += '\n' + lines[i];
        close = closingQuote(body);
      }
      if (close < 0) {
        // Unclosed: only this line is bad; the lines after it are read normally.
        i = start;
        invalid.push({line: start + 1, text: raw});
        continue;
      }
      value = body.slice(0, close).replace(/\\(.)/g, (all, c: string) => ESCAPES[c] ?? all);
    } else if (rest.startsWith("'")) {
      const close = rest.indexOf("'", 1);
      if (close < 0) {
        invalid.push({line: start + 1, text: raw});
        continue;
      }
      value = rest.slice(1, close);
    } else {
      rest = rest.replace(/\s+#.*$/, '');
      value = rest.trim();
    }
    if (found.has(name)) {
      repeated.add(name);
      found.delete(name);
    }
    found.set(name, {name, value, line: start + 1});
  }
  return {items: [...found.values()], invalid, repeated: [...repeated]};
}

/** Index of the first unescaped `"` in `s`, or -1. */
function closingQuote(s: string): number {
  for (let i = 0; i < s.length; i++) {
    if (s[i] === '\\') i += 1;
    else if (s[i] === '"') return i;
  }
  return -1;
}
