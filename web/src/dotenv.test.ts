import {describe, expect, it} from 'vitest';

import {parseDotenv} from './dotenv';

describe('parseDotenv', () => {
  it('reads comments, export, quotes and inline comments', () => {
    const r = parseDotenv(
      [
        '# db',
        '',
        'export DB_HOST=10.0.0.1  # primary',
        "DB_USER='ro # not a comment'",
        'DB_PASSWORD="p@ss \\"x\\"\\nline2"',
        'DB_PORT: 5432',
        'EMPTY=',
        'URL=postgres://a:b@h/db#frag',
      ].join('\n'),
    );
    expect(r.items.map((i) => [i.name, i.value])).toEqual([
      ['DB_HOST', '10.0.0.1'],
      ['DB_USER', 'ro # not a comment'],
      ['DB_PASSWORD', 'p@ss "x"\nline2'],
      ['DB_PORT', '5432'],
      ['EMPTY', ''],
      ['URL', 'postgres://a:b@h/db#frag'],
    ]);
    expect(r.invalid).toEqual([]);
  });

  it('spans lines in double quotes and reports bad lines and repeats', () => {
    const r = parseDotenv('KEY="-----BEGIN\nabc\n-----END"\n1BAD=x\njust text\nA=1\nA=2\nOPEN="never closed');
    expect(r.items.map((i) => [i.name, i.value, i.line])).toEqual([
      ['KEY', '-----BEGIN\nabc\n-----END', 1],
      ['A', '2', 7],
    ]);
    expect(r.invalid.map((l) => l.line)).toEqual([4, 5, 8]);
    expect(r.repeated).toEqual(['A']);
  });

  it('keeps reading after an unclosed quote', () => {
    const r = parseDotenv('BAD="oops\nGOOD=1');
    expect(r.items.map((i) => i.name)).toEqual(['GOOD']);
    expect(r.invalid.map((l) => l.line)).toEqual([1]);
  });
});
