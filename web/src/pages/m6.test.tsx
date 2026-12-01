import {act, screen, waitFor} from '@testing-library/react';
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
  last_message: '你好',
  unread: 2,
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
  bot_id: null,
  sender_name: '',
  kind: 'text',
  content: '',
  meta: {},
  status: 'done',
  created_at: '2026-11-07T00:00:00Z',
  ...over,
});

test('chat list, send and streamed reply', async () => {
  const api = mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/chats': () => [200, [chat]],
    'GET /api/chats/3': () => [200, detail],
    'GET /api/chats/3/messages?limit=50': () => [200, [msg(1, {user_id: 1, sender_name: 'Alice', content: '你好'})]],
    'POST /api/chats/3/read': () => [200, {}],
    'POST /api/chats/3/messages': (body) => [201, msg(2, {user_id: 1, sender_name: 'Alice', content: (body as {content: string}).content})],
  });
  renderAt('/chats/3');
  expect(await screen.findByText('你好', {selector: 'p'})).toBeInTheDocument();

  await userEvent.type(screen.getByRole('textbox', {name: '消息'}), '写个按钮{Enter}');
  await waitFor(() =>
    expect(api.mock.calls.some(([u, i]) => u === '/api/chats/3/messages' && (i as RequestInit).method === 'POST')).toBe(true),
  );
  expect(await screen.findByText('写个按钮')).toBeInTheDocument();

  await waitFor(() => expect(FakeSocket.last).not.toBeNull());
  act(() => FakeSocket.last!.emit({type: 'bot.status', chat_id: 3, bot_id: 7, state: 'queued'}));
  expect(await screen.findByText(/前端小王 排队中/)).toBeInTheDocument();
  expect(screen.getByRole('button', {name: '停止'})).toBeInTheDocument();
  act(() => {
    FakeSocket.last!.emit({type: 'bot.status', chat_id: 3, bot_id: 7, state: 'running'});
    FakeSocket.last!.emit({type: 'message.created', chat_id: 3, message: msg(4, {bot_id: 7, sender_name: '前端小王', status: 'streaming'})});
    FakeSocket.last!.emit({type: 'message.delta', chat_id: 3, message_id: 4, text: '好的，'});
    FakeSocket.last!.emit({type: 'message.delta', chat_id: 3, message_id: 4, text: '马上写'});
  });
  expect(await screen.findByText('好的，马上写')).toBeInTheDocument();
  expect(screen.getByText(/前端小王 正在工作/)).toBeInTheDocument();
  expect(screen.getByRole('button', {name: '停止'})).toBeInTheDocument();

  act(() => FakeSocket.last!.emit({type: 'bot.status', chat_id: 3, bot_id: 7, state: 'idle'}));
  await waitFor(() => expect(screen.queryByRole('button', {name: '停止'})).toBeNull());
});

test('index redirects to chats with empty state', async () => {
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/chats': () => [200, []],
  });
  renderAt('/');
  expect(await screen.findByText('还没有会话')).toBeInTheDocument();
});

test('unsent text survives leaving the chat and clears once sent', async () => {
  localStorage.clear();
  const routes = {
    'POST /api/auth/refresh': () => [200, tokenFor(alice)] as [number, unknown],
    'GET /api/chats': () => [200, [chat]] as [number, unknown],
    'GET /api/chats/3': () => [200, detail] as [number, unknown],
    'GET /api/chats/3/messages?limit=50': () => [200, []] as [number, unknown],
    'POST /api/chats/3/read': () => [200, {}] as [number, unknown],
    'POST /api/chats/3/messages': (body: unknown) =>
      [201, msg(2, {user_id: 1, sender_name: 'Alice', content: (body as {content: string}).content})] as [number, unknown],
  };
  mockApi(routes);
  const first = renderAt('/chats/3');
  await userEvent.type(await screen.findByRole('textbox', {name: '消息'}), '写到一半');
  first.unmount();

  renderAt('/chats/3');
  const box = await screen.findByRole('textbox', {name: '消息'});
  expect(box).toHaveTextContent('写到一半');
  await userEvent.type(box, '{Enter}');
  await waitFor(() => expect(box).toHaveTextContent(''));
  expect(localStorage.length).toBe(0);
});
