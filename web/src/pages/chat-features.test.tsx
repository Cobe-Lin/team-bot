import {Editor} from '@tiptap/react';
import {screen, waitFor} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {afterEach, beforeEach, expect, test, vi} from 'vitest';

import {alice, mockApi, renderAt, tokenFor} from '../test-utils';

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

test('WYSIWYG composer turns - into a live bullet list, supports inline formatting and toolbar without preview split', async () => {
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
        msg(10 + sentBodies.length, {
          user_id: 1,
          bot_id: null,
          sender_name: 'Alice',
          content: (body as {content: string}).content,
        }),
      ];
    },
  });

  renderAt('/chats/3');
  const box = await screen.findByRole('textbox', {name: '消息'});

  // Typing "- 你好" immediately renders a real bullet list inside the composer.
  await userEvent.click(box);
  await userEvent.type(box, '- 你好');
  await waitFor(() => expect(box.querySelector('ul li')).not.toBeNull());
  expect(box.querySelector('ul li')).toHaveTextContent('你好');

  // There is no separate Edit / Preview mode switch.
  await userEvent.click(screen.getByRole('button', {name: 'Markdown 格式'}));
  expect(screen.getByRole('toolbar', {name: 'Markdown 格式工具栏'})).toBeInTheDocument();
  expect(screen.queryByRole('button', {name: '预览'})).not.toBeInTheDocument();
  expect(screen.getByRole('button', {name: '无序列表'})).toHaveAttribute('aria-pressed', 'true');

  // Sending serializes the WYSIWYG list cleanly as Markdown and renders it in the message list.
  await userEvent.click(screen.getByRole('button', {name: '发送'}));
  await waitFor(() => expect(sentBodies).toHaveLength(1));
  expect((sentBodies[0] as {content: string}).content).toBe('- 你好');
  expect(await screen.findByText('你好', {selector: 'li'})).toBeInTheDocument();

  // Inline Markdown (bold + inline code) works immediately after CJK characters.
  await userEvent.click(box);
  await userEvent.type(box, '请检查**重点**配置');
  await waitFor(() => expect(box.querySelector('strong')).toHaveTextContent('重点'));
  await userEvent.click(screen.getByRole('button', {name: '发送'}));
  await waitFor(() => expect(sentBodies).toHaveLength(2));
  expect((sentBodies[1] as {content: string}).content).toBe('请检查**重点**配置');

  // Inside a live code block, Enter inserts a newline instead of prematurely sending.
  await userEvent.click(screen.getByRole('button', {name: '代码块'}));
  await waitFor(() => expect(box.querySelector('pre code')).not.toBeNull());
  await userEvent.type(box, 'const x = 1{Enter}const y = 2', {skipClick: true});
  expect(sentBodies).toHaveLength(2);
  await userEvent.click(screen.getByRole('button', {name: '发送'}));
  await waitFor(() => expect(sentBodies).toHaveLength(3));
  expect((sentBodies[2] as {content: string}).content).toBe('```\nconst x = 1\nconst y = 2\n```');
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

test('typing in group chat does not re-render existing messages or thrash localStorage per keystroke', async () => {
  const group = {
    id: 4,
    kind: 'group',
    title: '研发群',
    project_id: 5,
    project_name: 'shop',
    created_by: 1,
    updated_at: '2026-12-01T00:00:00Z',
    avatar_url: null,
    last_message: '',
    unread: 0,
    members: [
      {id: 1, user_id: 1, bot_id: null, name: 'Alice', avatar_url: null, added_by: null, repo_ids: [], env_var_ids: []},
      {id: 2, user_id: null, bot_id: 7, name: '后端工程师', avatar_url: null, added_by: 1, repo_ids: [], env_var_ids: []},
    ],
    busy_bot_ids: [],
    queued_bot_ids: [],
  };
  const existing = Array.from({length: 12}, (_, i) =>
    msg(100 + i, {chat_id: 4, content: `第 ${i + 1} 条历史消息 **重点**`}),
  );

  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/chats': () => [200, [group]],
    'GET /api/chats/4': () => [200, group],
    'GET /api/chats/4/messages?limit=50': () => [200, existing],
    'POST /api/chats/4/read': () => [200, {}],
  });

  const setItemSpy = vi.spyOn(Storage.prototype, 'setItem');
  const setOptionsSpy = vi.spyOn(Editor.prototype, 'setOptions');
  renderAt('/chats/4');
  await screen.findByText('第 12 条历史消息');
  const box = await screen.findByRole('textbox', {name: '消息'});
  setItemSpy.mockClear();
  setOptionsSpy.mockClear();

  // Type a 20-char sentence including an @mention without waiting for the 400ms draft debounce.
  await userEvent.click(box);
  await userEvent.type(box, '手机上快速输入一大段话测试性能 @后端');

  // Typing must never call editor.setOptions (which forces ProseMirror setProps/updateState mid-IME).
  expect(setOptionsSpy).not.toHaveBeenCalled();

  // Draft persistence must be debounced rather than writing localStorage synchronously on every keystroke.
  const draftWrites = setItemSpy.mock.calls.filter(([k]) => String(k).startsWith('team-bot:draft:'));
  expect(draftWrites.length).toBeLessThan(3);

  // @mention autocomplete still opens cleanly inside GroupComposer.
  expect(await screen.findByRole('option', {name: /后端工程师/})).toBeInTheDocument();
  setItemSpy.mockRestore();
  setOptionsSpy.mockRestore();
});
