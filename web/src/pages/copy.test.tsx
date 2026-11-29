import {screen, waitFor} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {afterEach, beforeEach, expect, test, vi} from 'vitest';

import * as clipboard from '../clipboard';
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
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const chat = {
  id: 3,
  kind: 'dm',
  title: '数据小王',
  project_id: null,
  project_name: null,
  created_by: 1,
  updated_at: '2026-11-23T00:00:00Z',
  avatar_url: null,
  last_message: '',
  unread: 0,
  busy: false,
};

const detail = {
  ...chat,
  members: [
    {id: 1, user_id: 1, bot_id: null, name: 'Alice', avatar_url: null, harness: null, added_by: null, repo_ids: [], env_var_ids: []},
    {id: 2, user_id: null, bot_id: 7, name: '数据小王', avatar_url: null, harness: 'claude', added_by: 1, repo_ids: [], env_var_ids: []},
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
  created_at: '2026-11-23T00:00:00Z',
  ...over,
});

test('chat messages offer a quick copy button with feedback', async () => {
  const spy = vi.spyOn(clipboard, 'copyText').mockResolvedValue(true);
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/chats': () => [200, [chat]],
    'GET /api/chats/3': () => [200, detail],
    'GET /api/chats/3/messages?limit=50': () => [
      200,
      [
        msg(1, {user_id: 1, bot_id: null, sender_name: 'Alice', content: '帮我查一下 Q3 营收'}),
        msg(2, {content: 'Q3 营收为 **120 万**'}),
        msg(3, {content: '正在生成中…', status: 'streaming'}),
        msg(4, {content: '', meta: {attachments: [{id: 9, filename: 'a.png', size: 10, content_type: 'image/png'}]}}),
        msg(5, {kind: 'recalled'}),
      ],
    ],
    'POST /api/chats/3/read': () => [204],
  });

  renderAt('/chats/3');
  const copyMine = await screen.findByRole('button', {name: '复制 Alice 的消息'});
  const copyBot = screen.getByRole('button', {name: '复制 数据小王 的消息'});
  // Streaming, attachment-only and recalled rows do not render a copy button.
  expect(screen.getAllByRole('button', {name: /^复制 /})).toHaveLength(2);

  await userEvent.click(copyBot);
  await waitFor(() => expect(spy).toHaveBeenCalledWith('Q3 营收为 **120 万**'));
  expect(await screen.findByRole('button', {name: '已复制'})).toBeInTheDocument();

  await userEvent.click(copyMine);
  await waitFor(() => expect(spy).toHaveBeenCalledWith('帮我查一下 Q3 营收'));
});

test('shared page messages also offer a quick copy button', async () => {
  const spy = vi.spyOn(clipboard, 'copyText').mockResolvedValue(true);
  mockApi({
    'POST /api/auth/refresh': () => [401, {detail: 'invalid_refresh'}],
    'GET /api/shares/abc': () => [
      200,
      {
        token: 'abc',
        title: '周报',
        chat_title: '数据小王',
        visibility: 'public',
        creator_name: 'Alice',
        is_creator: false,
        created_at: '2026-11-23T00:00:00Z',
        messages: [
          {
            id: 2,
            sender_name: '数据小王',
            sender_kind: 'bot',
            content: '本周新增 120 人',
            status: 'done',
            created_at: '2026-11-23T00:00:00Z',
            attachments: [],
          },
        ],
      },
    ],
  });

  renderAt('/s/abc');
  await userEvent.click(await screen.findByRole('button', {name: '复制 数据小王 的消息'}));
  await waitFor(() => expect(spy).toHaveBeenCalledWith('本周新增 120 人'));
  expect(await screen.findByRole('button', {name: '已复制'})).toBeInTheDocument();
});
