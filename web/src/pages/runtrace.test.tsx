import {act, screen, waitFor, within} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {afterEach, beforeEach, expect, test, vi} from 'vitest';

import {alice, mockApi, renderAt, tokenFor} from '../test-utils';

/** Minimal WebSocket double that tests can push server events through. */
class FakeSocket {
  static OPEN = 1;
  static last: FakeSocket | null = null;
  onopen: (() => void) | null = null;
  onmessage: ((e: {data: string}) => void) | null = null;
  onclose: ((e: {code: number}) => void) | null = null;
  readyState = 1;
  constructor(public url: string) {
    FakeSocket.last = this;
    setTimeout(() => this.onopen?.(), 0);
  }
  send() {}
  close() {}
  emit(event: unknown) {
    this.onmessage?.({data: JSON.stringify(event)});
  }
}

beforeEach(() => vi.stubGlobal('WebSocket', FakeSocket));
afterEach(() => vi.unstubAllGlobals());

const chat = {
  id: 3,
  kind: 'dm',
  title: '前端小王',
  project_id: null,
  project_name: null,
  created_by: 1,
  updated_at: '2026-11-07T00:00:00Z',
  avatar_url: null,
  last_message: '写好了',
  unread: 2,
  busy: false,
};
const detail = {
  ...chat,
  members: [
    {user_id: 1, bot_id: null, name: 'Alice', avatar_url: null, repo_ids: [], env_var_ids: []},
    {user_id: null, bot_id: 7, name: '前端小王', avatar_url: null, repo_ids: [], env_var_ids: []},
  ],
  busy_bot_ids: [],
};
const msg = (id: number, over: object) => ({
  id,
  chat_id: 3,
  user_id: null,
  bot_id: 7,
  sender_name: '前端小王',
  kind: 'text',
  content: '',
  meta: {},
  status: 'done',
  created_at: '2026-11-07T00:00:00Z',
  ...over,
});

test('nav shows unread count while on another page', async () => {
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/chats': () => [200, [chat]],
  });
  renderAt('/bots');
  const nav = (await screen.findAllByRole('link', {name: /聊天/}))[0];
  await waitFor(() => expect(within(nav).getByLabelText('2 条未读')).toBeInTheDocument());
});

test('reply trace streams thinking, then collapses to a summary that expands', async () => {
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/chats': () => [200, [chat]],
    'GET /api/chats/3': () => [200, detail],
    'GET /api/chats/3/messages?limit=50': () => [200, []],
    'POST /api/chats/3/read': () => [200, {}],
  });
  renderAt('/chats/3');
  await screen.findByRole('textbox', {name: '消息'});
  await waitFor(() => expect(FakeSocket.last).not.toBeNull());

  const running = msg(4, {status: 'streaming', meta: {started_at: new Date().toISOString(), tools: []}});
  act(() => {
    FakeSocket.last!.emit({type: 'message.created', chat_id: 3, message: running});
    FakeSocket.last!.emit({type: 'message.thinking', chat_id: 3, message_id: 4, text: '先看看'});
    FakeSocket.last!.emit({type: 'message.thinking', chat_id: 3, message_id: 4, text: '目录'});
  });
  expect(await screen.findByText(/正在思考/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', {name: /正在思考/}));
  expect(screen.getByText('先看看目录')).toBeInTheDocument();

  const tools = [{id: 't1', name: 'Bash', summary: 'ls', ok: true, input: '{"command": "ls"}', output: 'a.txt'}];
  act(() =>
    FakeSocket.last!.emit({
      type: 'message.updated',
      chat_id: 3,
      message: msg(4, {content: '写好了', meta: {thinking: '先看看目录', tools}}),
    }),
  );
  const summary = await screen.findByRole('button', {name: /已思考 · 调用 1 个工具/});
  expect(summary).toHaveAttribute('aria-expanded', 'false');
  expect(screen.queryByText('先看看目录')).toBeNull();
  await userEvent.click(summary);
  expect(screen.getByText('先看看目录')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', {name: /Bash/}));
  expect(screen.getByText('a.txt')).toBeInTheDocument();
});

test('a trimmed history reply fetches its full process when opened', async () => {
  let fetched = 0;
  const slim = {thinking: '先看看', trimmed: true, tools: [{id: 't1', name: 'Bash', summary: 'ls', ok: true, has_output: true}]};
  const full = {thinking: '先看看目录结构再动手', tools: [{id: 't1', name: 'Bash', summary: 'ls', ok: true, output: 'a.txt'}]};
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/chats': () => [200, [chat]],
    'GET /api/chats/3': () => [200, detail],
    'GET /api/chats/3/messages?limit=50': () => [200, [msg(4, {content: '写好了', meta: slim})]],
    'GET /api/chats/3/messages/4': () => {
      fetched += 1;
      return [200, msg(4, {content: '写好了', meta: full})];
    },
    'POST /api/chats/3/read': () => [200, {}],
  });
  renderAt('/chats/3');
  const summary = await screen.findByRole('button', {name: /已思考 · 调用 1 个工具/});
  expect(fetched).toBe(0);
  await userEvent.click(summary);
  expect(await screen.findByText('先看看目录结构再动手')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', {name: /Bash/}));
  expect(screen.getByText('a.txt')).toBeInTheDocument();
  await userEvent.click(summary);
  await userEvent.click(summary);
  expect(fetched).toBe(1);
});

test('bot files: video plays inline, images open a lightbox', async () => {
  const files = [
    {id: 11, filename: 'demo.mp4', size: 10, content_type: 'video/mp4'},
    {id: 12, filename: 'chart.png', size: 10, content_type: 'image/png'},
  ];
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/chats': () => [200, [chat]],
    'GET /api/chats/3': () => [200, detail],
    'GET /api/chats/3/messages?limit=50': () => [
      200,
      [msg(4, {content: '图在这 ![架构](https://example.com/a.png)', meta: {attachments: files}})],
    ],
    'POST /api/chats/3/read': () => [200, {}],
  });
  renderAt('/chats/3');
  const video = await screen.findByLabelText('demo.mp4');
  expect(video.tagName).toBe('VIDEO');
  expect(video).toHaveAttribute('controls');
  expect(video.getAttribute('src')).toContain('/api/chats/3/attachments/11');

  await userEvent.click(screen.getByRole('button', {name: '预览 chart.png'}));
  const dialog = screen.getByRole('dialog', {name: 'chart.png'});
  expect(within(dialog).getByRole('img')).toHaveAttribute('src', expect.stringContaining('/attachments/12'));
  await userEvent.keyboard('{Escape}');
  expect(screen.queryByRole('dialog')).toBeNull();

  await userEvent.click(screen.getByRole('button', {name: '预览 架构'}));
  expect(screen.getByRole('dialog', {name: '架构'})).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', {name: '关闭预览'}));
  expect(screen.queryByRole('dialog')).toBeNull();
});

test('quote a message: chip above the input, quote_id sent, quote shown in the bubble', async () => {
  let sent: Record<string, unknown> | undefined;
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/chats': () => [200, [chat]],
    'GET /api/chats/3': () => [200, detail],
    'GET /api/chats/3/messages?limit=50': () => [200, [msg(4, {content: '方案：先做登录\n再做支付'})]],
    'POST /api/chats/3/read': () => [200, {}],
    'POST /api/chats/3/messages': (body) => {
      sent = body as Record<string, unknown>;
      return [
        201,
        msg(5, {
          user_id: 1,
          bot_id: null,
          sender_name: 'Alice',
          content: '评审一下',
          meta: {quote: {id: 4, sender_name: '前端小王', excerpt: '方案：先做登录 再做支付'}},
        }),
      ];
    },
  });
  renderAt('/chats/3');
  await userEvent.click(await screen.findByRole('button', {name: '引用 前端小王 的消息'}));
  const input = screen.getByRole('textbox', {name: '消息'});
  expect(input).toHaveFocus();
  const chip = screen.getByRole('button', {name: '取消引用'}).parentElement!;
  expect(chip).toHaveTextContent('引用 前端小王：方案：先做登录 再做支付');

  // Esc drops the quote; quoting again and sending carries its id.
  await userEvent.keyboard('{Escape}');
  expect(screen.queryByRole('button', {name: '取消引用'})).toBeNull();
  await userEvent.click(screen.getByRole('button', {name: '引用 前端小王 的消息'}));
  await userEvent.type(input, '评审一下{Enter}');
  await waitFor(() => expect(sent).toMatchObject({content: '评审一下', quote_id: 4}));
  expect(screen.queryByRole('button', {name: '取消引用'})).toBeNull();
  expect(await screen.findByRole('button', {name: '查看 前端小王 的原消息'})).toBeInTheDocument();
});

test('clicking a quote of an unloaded message loads earlier pages and jumps to it', async () => {
  const older = Array.from({length: 50}, (_, i) => msg(i + 1, {content: `旧消息 ${i + 1}`}));
  const recent = Array.from({length: 50}, (_, i) =>
    msg(i + 51, {
      content: `新消息 ${i + 51}`,
      meta: i === 49 ? {quote: {id: 3, sender_name: '前端小王', excerpt: '旧消息 3'}} : {},
    }),
  );
  let fetchedBefore = false;
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/chats': () => [200, [chat]],
    'GET /api/chats/3': () => [200, detail],
    'GET /api/chats/3/messages?limit=50': () => [200, recent],
    'GET /api/chats/3/messages?limit=200&before=51': () => {
      fetchedBefore = true;
      return [200, older];
    },
    'POST /api/chats/3/read': () => [200, {}],
  });
  renderAt('/chats/3');
  const quote = await screen.findByRole('button', {name: '查看 前端小王 的原消息'});
  expect(document.getElementById('msg-3')).toBeNull();
  await userEvent.click(quote);
  await waitFor(() => expect(document.getElementById('msg-3')).not.toBeNull());
  expect(fetchedBefore).toBe(true);
  await waitFor(() => expect(document.getElementById('msg-3')).toHaveClass('quote-flash'));
  expect(screen.queryByText('原消息已不在此会话中')).toBeNull();
  // Everything was loaded, so the "load earlier" button goes away.
  expect(screen.queryByRole('button', {name: '加载更早的消息'})).toBeNull();
});
