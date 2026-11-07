import {screen, waitFor, within} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {afterEach, beforeEach, expect, test, vi} from 'vitest';

import {alice, mockApi, renderAt, tokenFor} from '../test-utils';
import {mentionQuery} from './GroupChat';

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

const project = {
  id: 5,
  name: 'shop',
  description: '商城',
  path: '/p/shop',
  owner_id: 1,
  owner_name: 'Alice',
  is_owner: true, can_edit: true,
  danger_config: {},
  repos: [{id: 9, name: 'shop', path: '/p/shop/shop', is_git: true}],
  created_at: '2026-11-07T00:00:00Z',
};
const bot = {id: 7, name: '前端小王', description: '', harness: 'claude', avatar_url: '/a.png', is_owner: true, can_edit: true};
const group = {
  id: 4,
  kind: 'group',
  title: 'shop',
  project_id: 5,
  project_name: 'shop',
  created_by: 1,
  updated_at: '2026-11-07T00:00:00Z',
  avatar_url: null,
  last_message: null,
  unread: 0,
  members: [
    {id: 1, user_id: 1, bot_id: null, name: 'Alice', avatar_url: null, added_by: null, repo_ids: [], env_var_ids: []},
    {id: 2, user_id: null, bot_id: 7, name: '前端小王', avatar_url: '/a.png', added_by: 1, repo_ids: [], env_var_ids: []},
  ],
  busy_bot_ids: [],
};

test('mentionQuery finds the @token at the caret', () => {
  expect(mentionQuery('hi @前端', 6)).toEqual({query: '前端', start: 3});
  expect(mentionQuery('mail a@b', 8)).toBeNull();
  expect(mentionQuery('@', 1)).toEqual({query: '', start: 0});
});

test('projects page quick-creates a project', async () => {
  let projects: unknown[] = [];
  const api = mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/projects': () => [200, projects],
    'POST /api/projects': () => {
      projects = [project];
      return [201, project];
    },
  });
  renderAt('/projects');
  await userEvent.click(await screen.findByRole('button', {name: /新建项目/}));
  const dialog = await screen.findByRole('dialog');
  await userEvent.type(within(dialog).getByLabelText('名称'), 'shop');
  await userEvent.click(within(dialog).getByRole('button', {name: '创建'}));
  expect(await screen.findByText('/p/shop/shop')).toBeInTheDocument();
  const call = api.mock.calls.find(([u, i]) => u === '/api/projects' && (i as RequestInit).method === 'POST');
  expect(JSON.parse(String(call![1]!.body))).toMatchObject({name: 'shop'});
});

test('group chat binds a repo and autocompletes mentions', async () => {
  const api = mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/chats': () => [200, [group]],
    'GET /api/chats/4': () => [200, group],
    'GET /api/chats/4/messages?limit=50': () => [200, []],
    'POST /api/chats/4/read': () => [200, {}],
    'GET /api/projects/5': () => [200, project],
    'GET /api/env-vars?project_id=5': () => [200, []],
    'PUT /api/chats/4/members/2/binding': () => [200, {}],
    'GET /api/bots?scope=usable': () => [200, [bot]],
  });
  renderAt('/chats/4');

  const box = await screen.findByRole('textbox', {name: '消息'});
  await userEvent.type(box, '@前端');
  const option = await screen.findByRole('option', {name: /前端小王/});
  await userEvent.click(within(option).getByRole('button'));
  expect(box).toHaveValue('@前端小王 ');

  await userEvent.click(screen.getByRole('button', {name: '成员'}));
  await userEvent.click((await screen.findAllByRole('button', {name: '配置 前端小王'}))[0]);
  const dialog = await screen.findByRole('dialog');
  await userEvent.click(await within(dialog).findByRole('checkbox'));
  await userEvent.click(within(dialog).getByRole('button', {name: '保存'}));
  await waitFor(() => {
    const call = api.mock.calls.find(([u]) => u === '/api/chats/4/members/2/binding');
    expect(JSON.parse(String(call![1]!.body))).toEqual({repo_ids: [9], env_var_ids: []});
  });
});
