import {screen, waitFor} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {expect, test} from 'vitest';

import {alice, mockApi, renderAt, tokenFor} from '../test-utils';

const schedule = {
  id: 4,
  bot_id: 7,
  bot_name: 'Coder',
  owner_id: 1,
  owner_name: 'Alice',
  can_manage: true,
  chat_id: 3,
  chat_kind: 'dm',
  chat_title: 'Coder',
  project_id: null,
  description: '工作日早上汇报',
  cron: '0 9 * * 1-5',
  timezone: 'Asia/Shanghai',
  instruction: '汇报进度',
  enabled: true,
  last_run_at: null,
  last_status: null,
  next_run_at: '2026-11-09T01:00:00Z',
  created_at: '2026-11-07T00:00:00Z',
};

const bot = {
  id: 7,
  owner_id: 2,
  owner_name: 'Bob',
  name: 'Coder',
  description: '写代码',
  harness: 'claude',
  model: null,
  effort: null,
  visibility: 'public',
  allow_reference: true,
  forked_from_id: null,
  system_kind: null,
  is_owner: false,
  can_edit: false,
  can_use: true,
  avatar_url: '/api/bots/7/avatar',
  extensions: [],
  danger_config: {},
  env_var_ids: null,
  has_api_key: null,
  email: null,
  smtp: null,
  created_at: '',
  updated_at: '',
};

function bodyOf(api: ReturnType<typeof mockApi>, url: string, method = 'POST') {
  const call = api.mock.calls.find(([u, i]) => u === url && ((i as RequestInit | undefined)?.method ?? 'GET') === method);
  return call ? JSON.parse(String((call[1] as RequestInit).body)) : undefined;
}

test('bot detail shows who assigned each task and where it posts', async () => {
  const group = {...schedule, id: 5, owner_id: 9, owner_name: 'Carol', can_manage: false, chat_id: 8, chat_kind: 'group', chat_title: '网店开发', description: '每晚构建'};
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/bots/7': () => [200, bot],
    'GET /api/bots/7/schedules': () => [200, [schedule, group]],
  });
  renderAt('/bots/7');
  expect(await screen.findByText('工作日早上汇报')).toBeInTheDocument();
  expect(screen.getByRole('link', {name: 'Alice 与 Coder 的私聊'})).toHaveAttribute('href', '/chats/3');
  expect(screen.getByRole('link', {name: '群聊「网店开发」'})).toHaveAttribute('href', '/chats/8');
  expect(screen.getByText('Carol')).toBeInTheDocument();
  // Only the assigner gets controls.
  expect(screen.getByRole('button', {name: '删除 工作日早上汇报'})).toBeInTheDocument();
  expect(screen.queryByRole('button', {name: '删除 每晚构建'})).not.toBeInTheDocument();
});

test('assigner toggles, runs, edits and deletes a task', async () => {
  let list: Record<string, unknown>[] = [schedule];
  const api = mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/bots/7': () => [200, bot],
    'GET /api/bots/7/schedules': () => [200, list],
    'PATCH /api/schedules/4': (body) => {
      list = [{...list[0], ...(body as object)}];
      return [200, list[0]];
    },
    'POST /api/schedules/4/run': () => [200, schedule],
    'DELETE /api/schedules/4': () => {
      list = [];
      return [204];
    },
  });
  window.confirm = () => true;
  renderAt('/bots/7');
  await userEvent.click(await screen.findByRole('checkbox', {name: '启用 工作日早上汇报'}));
  expect(await screen.findByText('已暂停')).toBeInTheDocument();
  expect(bodyOf(api, '/api/schedules/4', 'PATCH')).toEqual({enabled: false});
  await userEvent.click(screen.getByRole('button', {name: '立即运行 工作日早上汇报'}));
  await waitFor(() => expect(api.mock.calls.some(([u]) => u === '/api/schedules/4/run')).toBe(true));

  await userEvent.click(screen.getByRole('button', {name: '编辑 工作日早上汇报'}));
  const cron = screen.getByLabelText('Cron');
  await userEvent.clear(cron);
  await userEvent.type(cron, '30 18 * * *');
  await userEvent.click(screen.getByRole('button', {name: '保存'}));
  expect(await screen.findByText('30 18 * * *')).toBeInTheDocument();

  await userEvent.click(screen.getByRole('button', {name: '删除 工作日早上汇报'}));
  expect(await screen.findByText('还没有你可见的定时任务')).toBeInTheDocument();
});

test('the old schedules page redirects to bots', async () => {
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/bots?scope=market': () => [200, []],
  });
  renderAt('/schedules');
  expect(await screen.findByRole('heading', {name: /Bot/})).toBeInTheDocument();
});
