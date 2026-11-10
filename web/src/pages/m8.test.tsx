import {screen, waitFor, within} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {afterEach, beforeEach, expect, test, vi} from 'vitest';

import {alice, mockApi, renderAt, tokenFor} from '../test-utils';

class FakeSocket {
  static OPEN = 1;
  onopen: (() => void) | null = null;
  onmessage: ((e: {data: string}) => void) | null = null;
  onclose: ((e: {code: number}) => void) | null = null;
  readyState = 1;
  send() {}
  close() {}
}

beforeEach(() => vi.stubGlobal('WebSocket', FakeSocket));
afterEach(() => vi.unstubAllGlobals());

const dm = {
  id: 3,
  kind: 'dm',
  title: 'Coder',
  project_id: null,
  project_name: null,
  created_by: 1,
  updated_at: '2026-11-07T00:00:00Z',
  avatar_url: null,
  last_message: null,
  unread: 0,
  members: [
    {id: 1, user_id: 1, bot_id: null, name: 'Alice', avatar_url: null, added_by: null, repo_ids: [], env_var_ids: []},
    {id: 2, user_id: null, bot_id: 7, name: 'Coder', avatar_url: null, added_by: 1, repo_ids: [], env_var_ids: []},
  ],
  busy_bot_ids: [7],
};

const card = {
  id: 11,
  chat_id: 3,
  user_id: null,
  bot_id: 7,
  sender_name: 'Coder',
  kind: 'approval',
  content: 'rm -rf build',
  meta: {
    approval_id: 21,
    status: 'pending',
    tool: 'Bash',
    summary: 'rm -rf build',
    categories: [{id: 'delete_files', label: '删除文件'}],
    decided_by: null,
  },
  status: 'done',
  created_at: '2026-11-07T00:00:00Z',
};

const grant = {
  id: 31,
  bot_id: 7,
  bot_name: 'Coder',
  user_id: 1,
  user_name: 'Alice',
  category: 'delete_files',
  label: '删除文件',
  expires_at: null,
  created_at: '2026-11-07T00:00:00Z',
};

test('approval card approves with a bypass and the grant can be revoked', async () => {
  let grants = [grant];
  const api = mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/chats': () => [200, [dm]],
    'GET /api/chats/3': () => [200, dm],
    'GET /api/chats/3/messages?limit=50': () => [200, [card]],
    'POST /api/chats/3/read': () => [200, {}],
    'POST /api/approvals/21': () => [200, {id: 21, status: 'approved'}],
    'GET /api/chats/3/bypass': () => [200, grants],
    'DELETE /api/bypass/31': () => {
      grants = [];
      return [200];
    },
  });
  renderAt('/chats/3');

  const group = await screen.findByRole('group', {name: 'Coder 请求审批'});
  expect(within(group).getByText('删除文件')).toBeInTheDocument();
  await userEvent.selectOptions(within(group).getByLabelText('免审时长'), '1h');
  await userEvent.click(within(group).getByRole('button', {name: /批准/}));
  await waitFor(() => {
    const call = api.mock.calls.find(([u]) => u === '/api/approvals/21');
    expect(JSON.parse(String(call![1]!.body))).toEqual({approve: true, bypass: '1h'});
  });

  await userEvent.click(screen.getByRole('button', {name: '免审授权'}));
  const dialog = await screen.findByRole('dialog');
  await userEvent.click(await within(dialog).findByRole('button', {name: '撤销 Coder 删除文件'}));
  expect(await within(dialog).findByText('没有生效中的授权')).toBeInTheDocument();
});

test('decided cards show who handled them', async () => {
  const decided = {...card, meta: {...card.meta, status: 'denied', decided_by: 'Bob'}};
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/chats': () => [200, [dm]],
    'GET /api/chats/3': () => [200, dm],
    'GET /api/chats/3/messages?limit=50': () => [200, [decided]],
    'POST /api/chats/3/read': () => [200, {}],
  });
  renderAt('/chats/3');
  const group = await screen.findByRole('group', {name: 'Coder 请求审批'});
  expect(within(group).getByText('已拒绝')).toBeInTheDocument();
  expect(within(group).getByText('由 Bob 处理')).toBeInTheDocument();
  expect(within(group).queryByRole('button', {name: /批准/})).toBeNull();
});

test('admins browse the audit log', async () => {
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/audit?limit=100': () => [
      200,
      [
        {
          id: 1,
          action: 'secret.read',
          actor_name: null,
          bot_name: 'Coder',
          chat_id: 3,
          detail: {name: 'DB_PASSWORD'},
          created_at: '2026-11-07T00:00:00Z',
        },
      ],
    ],
  });
  renderAt('/admin/audit');
  expect(await screen.findByText('读取敏感变量')).toBeInTheDocument();
  expect(screen.getByText('DB_PASSWORD')).toBeInTheDocument();
});

test('project owners edit danger rules', async () => {
  const project = {
    id: 5,
    name: 'shop',
    description: '',
    path: '/p/shop',
    owner_id: 1,
    owner_name: 'Alice',
    is_owner: true, can_edit: true,
    danger_config: {},
    repos: [],
    created_at: '2026-11-07T00:00:00Z',
  };
  const api = mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/projects': () => [200, [project]],
    'GET /api/bots/danger-rules': () => [200, [{id: 'delete_files', label: '删除文件', description: 'rm 等'}]],
    'PATCH /api/projects/5': () => [200, project],
  });
  renderAt('/projects');
  await userEvent.click(await screen.findByRole('button', {name: 'shop 的安全规则'}));
  const dialog = await screen.findByRole('dialog');
  await userEvent.click(await within(dialog).findByRole('checkbox', {name: /删除文件/}));
  await userEvent.click(within(dialog).getByRole('button', {name: '保存'}));
  await waitFor(() => {
    const call = api.mock.calls.find(([u, i]) => u === '/api/projects/5' && (i as RequestInit).method === 'PATCH');
    expect(JSON.parse(String(call![1]!.body))).toEqual({danger_config: {disabled: ['delete_files'], extra: []}});
  });
});
