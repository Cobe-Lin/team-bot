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

test('recall your own message; recalled ones show a placeholder', async () => {
  const now = new Date().toISOString();
  let recalled = 0;
  vi.spyOn(window, 'confirm').mockReturnValue(true);
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/chats': () => [200, [chat]],
    'GET /api/chats/3': () => [200, detail],
    'GET /api/chats/3/messages?limit=50': () => [
      200,
      [
        msg(1, {user_id: 1, bot_id: null, sender_name: 'Alice', kind: 'recalled', created_at: now}),
        msg(2, {user_id: 1, bot_id: null, sender_name: 'Alice', content: '发错了', created_at: now}),
        msg(3, {content: '收到', created_at: now}),
        msg(4, {user_id: 1, bot_id: null, sender_name: 'Alice', content: '很久以前'}),
      ],
    ],
    'POST /api/chats/3/read': () => [200, {}],
    'POST /api/chats/3/messages/2/recall': () => {
      recalled += 1;
      return [200, msg(2, {user_id: 1, bot_id: null, kind: 'recalled'})];
    },
  });
  renderAt('/chats/3');
  expect(await screen.findByText('你 撤回了一条消息')).toBeInTheDocument();
  // Only Alice's recent message offers recall: not the bot's, not one older than a day.
  const buttons = await screen.findAllByRole('button', {name: '撤回这条消息'});
  expect(buttons).toHaveLength(1);
  // Pre-existing recalled message has no session copy, so no "重新编辑" button yet.
  expect(screen.queryByRole('button', {name: '重新编辑'})).not.toBeInTheDocument();

  await userEvent.click(buttons[0]);
  await waitFor(() => expect(recalled).toBe(1));

  // Recalling in the current session offers "重新编辑" which restores the text into the composer.
  const reedit = await screen.findByRole('button', {name: '重新编辑'});
  await userEvent.click(reedit);
  expect(screen.getByRole('textbox', {name: '消息'})).toHaveTextContent('发错了');
});
