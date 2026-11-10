import {screen, waitFor, within} from '@testing-library/react';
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

beforeEach(() => vi.stubGlobal('WebSocket', FakeSocket));
afterEach(() => vi.unstubAllGlobals());

const chat = {
  id: 3,
  kind: 'dm',
  title: '数据小王',
  project_id: null,
  project_name: null,
  created_by: 1,
  updated_at: '2026-11-07T00:00:00Z',
  avatar_url: null,
  last_message: '',
  unread: 0,
  busy: false,
};
const detail = {
  ...chat,
  members: [
    {user_id: 1, bot_id: null, name: 'Alice', avatar_url: null, repo_ids: [], env_var_ids: []},
    {user_id: null, bot_id: 7, name: '数据小王', avatar_url: null, repo_ids: [], env_var_ids: []},
  ],
  busy_bot_ids: [],
};
const msg = (id: number, over: object) => ({
  id,
  chat_id: 3,
  user_id: null,
  bot_id: 7,
  sender_name: '数据小王',
  kind: 'text',
  content: '',
  meta: {},
  status: 'done',
  created_at: '2026-11-07T00:00:00Z',
  ...over,
});

test('select messages and create a share link', async () => {
  let sent: unknown;
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/chats': () => [200, [chat]],
    'GET /api/chats/3': () => [200, detail],
    'GET /api/chats/3/messages?limit=50': () => [
      200,
      [
        msg(1, {user_id: 1, bot_id: null, sender_name: 'Alice', content: '本周数据？'}),
        msg(2, {content: '本周新增 120 人'}),
      ],
    ],
    'POST /api/chats/3/read': () => [200, {}],
    'POST /api/chats/3/shares': (body) => {
      sent = body;
      return [
        201,
        {
          token: 'abc',
          path: '/s/abc',
          title: '周报',
          visibility: 'public',
          message_count: 2,
          created_at: '2026-11-07T00:00:00Z',
        },
      ];
    },
  });
  renderAt('/chats/3');
  await userEvent.click(await screen.findByRole('button', {name: '选择 Alice 的消息以分享'}));
  const bar = screen.getByRole('toolbar', {name: '分享所选消息'});
  expect(within(bar).getByText('已选 1 条')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('checkbox', {name: '选择 数据小王 的消息'}));
  expect(within(bar).getByText('已选 2 条')).toBeInTheDocument();
  await userEvent.click(within(bar).getByRole('button', {name: /分享链接/}));
  await userEvent.type(await screen.findByLabelText('标题'), '周报');
  await userEvent.click(screen.getByLabelText(/任何人可见/));
  await userEvent.click(screen.getByRole('button', {name: '生成链接'}));
  expect(await screen.findByText(/\/s\/abc$/)).toBeInTheDocument();
  expect(sent).toEqual({message_ids: [1, 2], title: '周报', visibility: 'public'});
  await waitFor(() => expect(screen.queryByRole('toolbar', {name: '分享所选消息'})).toBeNull());
});

const view = {
  token: 'abc',
  title: '周报',
  chat_title: '数据小王',
  visibility: 'public',
  creator_name: 'Alice',
  is_creator: true,
  created_at: '2026-11-07T00:00:00Z',
  messages: [
    {
      id: 2,
      sender_name: '数据小王',
      sender_kind: 'bot',
      content: '**新增 120 人**',
      status: 'done',
      created_at: '2026-11-07T00:00:00Z',
      attachments: [],
    },
  ],
};

test('public share page renders signed out', async () => {
  mockApi({
    'POST /api/auth/refresh': () => [401, {detail: 'invalid_refresh'}],
    'GET /api/shares/abc': () => [200, {...view, is_creator: false}],
  });
  renderAt('/s/abc');
  expect(await screen.findByRole('heading', {name: '周报'})).toBeInTheDocument();
  expect(screen.getByText('新增 120 人').tagName).toBe('STRONG');
  expect(screen.queryByRole('button', {name: /停止分享/})).toBeNull();
});

test('login-only share asks visitors to sign in', async () => {
  mockApi({
    'POST /api/auth/refresh': () => [401, {detail: 'invalid_refresh'}],
    'GET /api/shares/abc': () => [401, {detail: 'login_required'}],
  });
  renderAt('/s/abc');
  expect(await screen.findByRole('link', {name: '去登录'})).toBeInTheDocument();
});

test('creator can stop sharing', async () => {
  let revoked = false;
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/shares/abc': () => [200, view],
    'DELETE /api/shares/abc': () => {
      revoked = true;
      return [204, undefined];
    },
  });
  renderAt('/s/abc');
  await userEvent.click(await screen.findByRole('button', {name: /停止分享/}));
  const dialog = await screen.findByRole('dialog');
  await userEvent.click(within(dialog).getByRole('button', {name: '停止分享'}));
  expect(await screen.findByText('已停止分享')).toBeInTheDocument();
  expect(revoked).toBe(true);
});
