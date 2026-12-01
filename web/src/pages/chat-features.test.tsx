import {fireEvent, screen, waitFor, within} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {afterEach, beforeEach, expect, test, vi} from 'vitest';

import {alice, mockApi, renderAt, tokenFor} from '../test-utils';
import {isInsideOpenFence} from './ChatsPage';

class FakeSocket {
  readyState = 1;
  onopen: (() => void) | null = null;
  onmessage: ((e: {data: string}) => void) | null = null;
  onclose: ((e: {code: number}) => void) | null = null;
  send() {}
  close() {}
}

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal('WebSocket', FakeSocket);
});
afterEach(() => vi.unstubAllGlobals());

const chat = {
  id: 3,
  kind: 'dm',
  title: '后端工程师',
  project_id: null,
  project_name: null,
  created_by: 1,
  updated_at: '2026-12-01T00:00:00Z',
  avatar_url: null,
  last_message: '',
  unread: 0,
  busy: false,
};
const detail = {
  ...chat,
  members: [
    {user_id: 1, bot_id: null, name: 'Alice', avatar_url: null, repo_ids: [], env_var_ids: []},
    {user_id: null, bot_id: 7, name: '后端工程师', avatar_url: null, repo_ids: [], env_var_ids: []},
  ],
  busy_bot_ids: [],
};
const msg = (id: number, over: object = {}) => ({
  id,
  chat_id: 3,
  user_id: null,
  bot_id: 7,
  sender_name: '后端工程师',
  kind: 'text',
  content: `message ${id}`,
  meta: {},
  status: 'done',
  created_at: '2026-12-01T00:00:00Z',
  ...over,
});

test('isInsideOpenFence detects unclosed triple-backtick fences', () => {
  expect(isInsideOpenFence('hello', 5)).toBe(false);
  expect(isInsideOpenFence('```python\nprint(1)', 18)).toBe(true);
  expect(isInsideOpenFence('```python\nprint(1)\n```\ndone', 27)).toBe(false);
});

test('composer supports Markdown toolbar, shortcuts, live preview and renders sent Markdown', async () => {
  const sentBodies: unknown[] = [];
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/chats': () => [200, [chat]],
    'GET /api/chats/3': () => [200, detail],
    'GET /api/chats/3/messages?limit=50': () => [200, []],
    'POST /api/chats/3/read': () => [200, {}],
    'POST /api/chats/3/messages': (body) => {
      sentBodies.push(body);
      return [
        201,
        msg(10, {
          user_id: 1,
          bot_id: null,
          sender_name: 'Alice',
          content: (body as {content: string}).content,
        }),
      ];
    },
  });

  renderAt('/chats/3');
  const box = (await screen.findByRole('textbox', {name: '消息'})) as HTMLTextAreaElement;

  // Toggle Markdown toolbar and apply bold formatting to selected text.
  await userEvent.click(screen.getByRole('button', {name: 'Markdown 格式'}));
  expect(screen.getByRole('toolbar', {name: 'Markdown 格式工具栏'})).toBeInTheDocument();

  await userEvent.type(box, '重点内容');
  box.setSelectionRange(0, 4);
  await userEvent.click(screen.getByRole('button', {name: '加粗'}));
  expect(box).toHaveValue('**重点内容**');

  // Switch to live preview and confirm bold renders as <strong>.
  await userEvent.click(screen.getByRole('button', {name: '预览'}));
  const preview = await screen.findByTestId('composer-preview');
  expect(within(preview).getByText('重点内容').tagName).toBe('STRONG');

  // Send directly from preview; sent user bubble also renders Markdown.
  await userEvent.click(screen.getByRole('button', {name: '发送'}));
  await waitFor(() => expect(sentBodies).toHaveLength(1));
  expect((sentBodies[0] as {content: string}).content).toBe('**重点内容**');

  const bubble = await screen.findByText('重点内容');
  expect(bubble.tagName).toBe('STRONG');

  // Inside an unclosed fenced code block, Enter does not prematurely send.
  const boxAgain = await screen.findByRole('textbox', {name: '消息'});
  await userEvent.type(boxAgain, '```ts{Shift>}{Enter}{/Shift}const x = 1');
  fireEvent.keyDown(boxAgain, {key: 'Enter'});
  expect(sentBodies).toHaveLength(1);
});

test('search jump loads older pages, computes exact scrollTop and stabilizes on layout shift', async () => {
  const scrollToSpy = vi.fn();
  const callbacks: ResizeObserverCallback[] = [];
  class FakeResizeObserver {
    constructor(cb: ResizeObserverCallback) {
      callbacks.push(cb);
    }
    observe() {}
    disconnect() {}
    unobserve() {}
  }
  vi.stubGlobal('ResizeObserver', FakeResizeObserver);

  const recent = Array.from({length: 50}, (_, i) => msg(51 + i));
  const older = Array.from({length: 50}, (_, i) =>
    msg(1 + i, i === 9 ? {content: '这里包含关键配置 pool_size=16'} : {}),
  );

  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/chats': () => [200, [chat]],
    'GET /api/chats/3': () => [200, detail],
    'GET /api/chats/3/messages?limit=50': () => [200, recent],
    'GET /api/chats/3/messages?limit=200&before=51': () => [200, older],
    'GET /api/chats/3/messages/search?q=pool_size': () => [200, [older[9]]],
    'POST /api/chats/3/read': () => [200, {}],
  });

  renderAt('/chats/3');
  await screen.findByText('message 100');

  // Mock real layout geometry on the scroll container and target message.
  const container = document.querySelector('.overflow-y-auto.bg-white') as HTMLElement;
  expect(container).toBeTruthy();
  Object.defineProperty(container, 'scrollHeight', {value: 4000, configurable: true});
  container.scrollTo = scrollToSpy;
  vi.spyOn(container, 'getBoundingClientRect').mockReturnValue({
    top: 100,
    bottom: 700,
    left: 0,
    right: 800,
    width: 800,
    height: 600,
    x: 0,
    y: 100,
    toJSON: () => ({}),
  });

  await userEvent.click(screen.getByRole('button', {name: '搜索聊天记录'}));
  await userEvent.type(await screen.findByLabelText('搜索关键词'), 'pool_size');
  const hit = await screen.findByRole('button', {name: /pool_size=16/});

  // Clicking the search hit pages in older messages and jumps cleanly.
  await userEvent.click(hit);
  await waitFor(() => expect(document.getElementById('msg-10')).not.toBeNull());
  const target = document.getElementById('msg-10')!;
  expect(target.classList.contains('quote-flash')).toBe(true);

  // Simulate an image above loading and shifting target downward; ResizeObserver re-pins it.
  vi.spyOn(target, 'getBoundingClientRect').mockReturnValue({
    top: 900,
    bottom: 980,
    left: 0,
    right: 600,
    width: 600,
    height: 80,
    x: 0,
    y: 900,
    toJSON: () => ({}),
  });
  scrollToSpy.mockClear();
  for (const cb of callbacks) cb([], {} as ResizeObserver);
  // Target offset = 900 - 100 + 0 = 800; centered = 800 - (600 - 80) / 2 = 540.
  expect(scrollToSpy).toHaveBeenCalledWith({top: 540, behavior: 'auto'});
});
