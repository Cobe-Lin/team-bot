/**
 * @fileoverview OpenUI blocks in bot replies render as components; other code stays code.
 */
import {render, screen} from '@testing-library/react';
import {beforeAll, describe, expect, it} from 'vitest';

import {hasOpenUI, Markdown} from './Markdown';

beforeAll(() => {
  // Charts measure their container; jsdom has no ResizeObserver.
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
});

const REPLY = [
  '本周共 3 单。',
  '',
  '```openui-lang',
  'root = Card([title, table])',
  'title = TextContent("订单统计", "large-heavy")',
  'table = Table([Col("日期", ["周一", "周二"]), Col("单数", [1, 2], "number")])',
  '```',
].join('\n');

describe('Markdown OpenUI blocks', () => {
  it('detects replies with a chart block', () => {
    expect(hasOpenUI(REPLY)).toBe(true);
    expect(hasOpenUI('```python\nprint(1)\n```')).toBe(false);
  });

  it('renders an openui-lang block as components', async () => {
    render(<Markdown>{REPLY}</Markdown>);
    // The chart library loads lazily, which takes a moment in jsdom.
    expect(await screen.findByTestId('openui-block', {}, {timeout: 10000})).toBeInTheDocument();
    expect(await screen.findByText('订单统计')).toBeInTheDocument();
    expect(screen.getByText('本周共 3 单。')).toBeInTheDocument();
  }, 15000);

  it('keeps ordinary code blocks as code', () => {
    const {container} = render(<Markdown>{'```python\nprint(1)\n```'}</Markdown>);
    expect(container.querySelector('pre code')?.textContent).toContain('print(1)');
    expect(screen.queryByTestId('openui-block')).not.toBeInTheDocument();
  });
});
