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

  it('renders the merged reply the bot prompt shows as its example', async () => {
    // Same block as VISUALIZATION in src/team_bot/chats/context.py.
    const example = [
      '本周新增用户 1,204，比上周多 12%，主要靠周五的活动拉动。',
      '```openui-lang',
      'root = Stack([kpis, trend, note])',
      'kpis = OverviewCardBlock([OverviewCardItem("users", Text("text", "新增用户"), MetricIndicatorInline("1,204", "较上周", {direction: "up", value: 12}))])',
      'trend = Card([CardHeader("每日新增", "周五活动当天达到峰值 314"), LineChart(["周一", "周二", "周三", "周四", "周五"], [Series("新增", [180, 210, 260, 240, 314])])])',
      'note = TextCallout("info", "建议", "下周把活动挪到周三，验证是否能拉平周中低谷")',
      '```',
    ].join('\n');
    render(<Markdown>{example}</Markdown>);
    expect(await screen.findByText('周五活动当天达到峰值 314', {}, {timeout: 10000})).toBeInTheDocument();
    expect(screen.getByText('下周把活动挪到周三，验证是否能拉平周中低谷')).toBeInTheDocument();
    expect(screen.getByText('新增用户')).toBeInTheDocument();
  }, 15000);

  it('keeps ordinary code blocks as code', () => {
    const {container} = render(<Markdown>{'```python\nprint(1)\n```'}</Markdown>);
    expect(container.querySelector('pre code')?.textContent).toContain('print(1)');
    expect(screen.queryByTestId('openui-block')).not.toBeInTheDocument();
  });
});

describe('strikethrough', () => {
  it('needs a double tilde, so ranges like 3~5 stay plain text', () => {
    const {container} = render(<Markdown>{'预计 3~5 天，最多 10~20 分钟。~~作废~~'}</Markdown>);
    expect(container.querySelectorAll('del')).toHaveLength(1);
    expect(container.querySelector('del')).toHaveTextContent('作废');
    expect(container).toHaveTextContent('预计 3~5 天，最多 10~20 分钟。');
  });
});

describe('HTML <br> line breaks', () => {
  it('renders <br>, <br/> and <br /> as real line breaks in paragraphs and table cells', () => {
    const md = [
      '**自动注册**<br>（文档 1 及评论 `c2`）',
      '',
      '| 问题 | 说明 |',
      '| --- | --- |',
      '| 第一行<br/>第二行<BR />第三行 | 正常 |',
    ].join('\n');
    const {container} = render(<Markdown>{md}</Markdown>);
    expect(container.querySelectorAll('p br')).toHaveLength(1);
    expect(container.querySelectorAll('td br')).toHaveLength(2);
    expect(container.textContent).not.toContain('<br>');
    expect(container.textContent).not.toContain('<br/>');
    expect(container.querySelector('code')).toHaveTextContent('c2');
  });

  it('keeps <br> inside code spans/blocks literal and does not render unsafe HTML', () => {
    const md = '行内代码 `<br>` 不转义，危险标签 <script>alert(1)</script> 也不执行。\n\n```html\n<br />\n```';
    const {container} = render(<Markdown>{md}</Markdown>);
    expect(container.querySelectorAll('br')).toHaveLength(0);
    expect(container.querySelector('script')).toBeNull();
    expect(container.querySelector('p code')).toHaveTextContent('<br>');
    expect(container.querySelector('pre code')).toHaveTextContent('<br />');
  });
});
