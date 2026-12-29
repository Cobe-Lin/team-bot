/**
 * @fileoverview OpenUI blocks in bot replies render as components; other code stays code.
 */
import {render, screen} from '@testing-library/react';
import {beforeAll, describe, expect, it} from 'vitest';

import {hasOpenUI, Markdown} from './Markdown';
import {preprocessMath} from './markdownMath';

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

describe('LaTeX math rendering', () => {
  it('renders inline $...$ and standalone single-line/multiline $$...$$ via KaTeX', () => {
    const md = [
      '离散动作 $A_t = [a_t, \\dots, a_{t+H-1}]$，条件向量 $z_t$（$H=8$ 为 93.1%）。$\\pi_{0.5}$ 表现稳定。',
      '',
      '$$\\dot{a}(t) = f_\\theta(a(t), z_t)$$',
      '',
      '$$',
      '\\mathcal{L}_{\\text{路径}}^{\\delta} = \\frac{1}{H}\\sum_{k=0}^{H-1} \\left\\| x_k \\right\\|_2^2',
      '$$',
    ].join('\n');
    const {container} = render(<Markdown>{md}</Markdown>);
    expect(container.querySelectorAll('.katex')).toHaveLength(6);
    expect(container.querySelectorAll('.katex-display')).toHaveLength(2);
    expect(container.querySelectorAll('.katex-html')).toHaveLength(6);
    expect(container.querySelectorAll('.katex-error')).toHaveLength(0);
    expect(container.textContent).not.toContain('$$');
    const visibleMath = Array.from(container.querySelectorAll('.katex-html'))
      .map((el) => el.textContent)
      .join(' ');
    expect(visibleMath).not.toContain('\\dot{a}');
    expect(visibleMath).not.toContain('\\mathcal');
  });

  it('supports \\(...\\) inline math, \\[...\\] display math, and ```math blocks', () => {
    const md = [
      '行内公式 \\( x^2 + y^2 = r^2 \\) 与块级公式：',
      '',
      '\\[',
      'E = mc^2',
      '\\]',
      '',
      '```math',
      'a^2 + b^2 = c^2',
      '```',
    ].join('\n');
    const {container} = render(<Markdown>{md}</Markdown>);
    expect(container.querySelectorAll('.katex')).toHaveLength(3);
    expect(container.querySelectorAll('.katex-display')).toHaveLength(2);
    expect(container.querySelectorAll('.katex-error')).toHaveLength(0);
    expect(container.querySelector('pre')).toBeNull();
  });

  it('preserves currency amounts, shell variables, regexes, and code blocks verbatim', () => {
    const md = [
      'Google Cloud $1,600 AI 赠金，Claude Duet 每周 $500 额度。',
      '价格从 $5.11→$8.50，比例 $200/$400，输入 $8/M 输入、$24/M 输出，总计 $0.028 (~$0.10)。',
      '预算$100，设$H=8$；Budget $100 ($x=1$)。',
      '行内代码 `$x+1$`、`\\(a+b\\)` 和命令 rm -rf "$SCRATCH/a" && mkdir -p "$SCRATCH/b"。',
      "正则 r'\\[字幕：[^\\]]*\\]' 不应被误判。",
      '',
      '```bash',
      'echo "$HOME" $$ \\(1+1\\)',
      '```',
    ].join('\n');
    const {container} = render(<Markdown>{md}</Markdown>);
    // Only the two genuine math expressions ($H=8$ and $x=1$) should render via KaTeX.
    expect(container.querySelectorAll('.katex')).toHaveLength(2);
    expect(container.querySelectorAll('.katex-error')).toHaveLength(0);
    expect(container.textContent).toContain('$1,600');
    expect(container.textContent).toContain('$500');
    expect(container.textContent).toContain('$5.11→$8.50');
    expect(container.textContent).toContain('$200/$400');
    expect(container.textContent).toContain('$8/M 输入、$24/M 输出');
    expect(container.textContent).toContain('~$0.10');
    expect(container.textContent).toContain('预算$100');
    expect(container.querySelector('pre code')?.textContent).toContain('echo "$HOME" $$ \\(1+1\\)');
  });

  it('degrades gracefully on incomplete streaming LaTeX without throwing', () => {
    const md = '正在推导：$$\\frac{1}{';
    const {container} = render(<Markdown streaming>{md}</Markdown>);
    expect(container.textContent).toContain('正在推导');
  });

  it('keeps blockquote prefixes intact for block math', () => {
    const out = preprocessMath('> $$E = mc^2$$');
    expect(out).toBe('> $$\n> E = mc^2\n> $$');
    const {container} = render(<Markdown>{'> $$E = mc^2$$'}</Markdown>);
    expect(container.querySelector('blockquote .katex-display')).not.toBeNull();
  });
});
