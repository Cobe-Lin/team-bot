import {render, screen, within} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {expect, test, vi} from 'vitest';

import type {ChatMessage, ToolCall} from '../types';
import {RunTrace, toolTree} from './RunTrace';

vi.mock('../auth', () => ({useAuth: () => ({authed: vi.fn()})}));

const tools: ToolCall[] = [
  {id: 'a', name: 'Task', summary: '调研 A', ok: true, before: '我先派两个 agent 分头查'},
  {id: 'a1', name: 'Grep', summary: 'foo', ok: true, parent: 'a'},
  {id: 'b', name: 'Task', summary: '调研 B', ok: true},
  {id: 'b1', name: 'Read', summary: 'x.py', ok: true, parent: 'b'},
  {id: 'b2', name: 'Bash', summary: 'ls', ok: true, parent: 'b'},
  {id: 'c', name: 'Write', summary: 'out.md', ok: true, parent: 'gone'},
];

const msg = {
  id: 1,
  chat_id: 1,
  status: 'done',
  content: '结论',
  created_at: '2026-11-11T00:00:00Z',
  meta: {tools},
} as unknown as ChatMessage;

test('toolTree nests subagent calls and keeps orphans at the top', () => {
  const tree = toolTree(tools);
  expect(tree.get('')?.map((t) => t.id)).toEqual(['a', 'b', 'c']);
  expect(tree.get('b')?.map((t) => t.id)).toEqual(['b1', 'b2']);
});

test('the trace shows subagents as a tree with the narration before each call', async () => {
  render(<RunTrace msg={msg} />);
  const pill = screen.getByRole('button', {expanded: false});
  expect(pill).toHaveTextContent('调用 6 个工具 · 2 个子 agent');
  await userEvent.click(pill);
  expect(screen.getByText('我先派两个 agent 分头查')).toBeInTheDocument();
  expect(screen.getByTitle('子 agent · 2 步')).toHaveTextContent('子 agent · 2 步');
  const second = screen.getByText('调研 B').closest('li')!;
  expect(within(second).getByText('x.py')).toBeInTheDocument();
  await userEvent.click(within(second).getByRole('button', {name: '收起子 agent 步骤'}));
  expect(within(second).queryByText('x.py')).not.toBeInTheDocument();
  expect(within(second).getByRole('button', {name: '展开子 agent 的 2 步'})).toBeInTheDocument();
});
