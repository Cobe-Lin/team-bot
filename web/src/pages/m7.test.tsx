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
  await userEvent.type(within(dialog).getByLabelText('项目名称'), 'shop');
  expect(within(dialog).getByLabelText('目录名')).toHaveValue('shop');
  await userEvent.click(within(dialog).getByRole('button', {name: '创建'}));
  expect(await screen.findByText('/p/shop/shop')).toBeInTheDocument();
  const call = api.mock.calls.find(([u, i]) => u === '/api/projects' && (i as RequestInit).method === 'POST');
  expect(JSON.parse(String(call![1]!.body))).toMatchObject({name: 'shop', dir: 'shop', repos: []});
});

test('new project takes a display name, a dir and repo addresses', async () => {
  const api = mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/projects': () => [200, []],
    'POST /api/projects': () => [201, project],
  });
  renderAt('/projects');
  await userEvent.click(await screen.findByRole('button', {name: /新建项目/}));
  const dialog = await screen.findByRole('dialog');
  await userEvent.type(within(dialog).getByLabelText('项目名称'), '网店 二期');
  expect(within(dialog).getByLabelText('目录名')).toHaveValue('');
  await userEvent.type(within(dialog).getByLabelText('目录名'), 'shop2');
  await userEvent.click(within(dialog).getByRole('button', {name: '添加仓库'}));
  await userEvent.type(within(dialog).getByLabelText('仓库 1 地址'), 'git@github.com:acme/web-app.git');
  expect(within(dialog).getByLabelText('仓库 1 目录名')).toHaveAttribute('placeholder', 'web-app');
  await userEvent.click(within(dialog).getByRole('button', {name: '添加仓库'}));
  await userEvent.type(within(dialog).getByLabelText('仓库 2 目录名'), 'docs');
  await userEvent.click(within(dialog).getByRole('button', {name: '创建'}));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  const call = api.mock.calls.find(([u, i]) => u === '/api/projects' && (i as RequestInit).method === 'POST');
  expect(JSON.parse(String(call![1]!.body))).toEqual({
    name: '网店 二期',
    dir: 'shop2',
    description: '',
    path: null,
    repos: [
      {url: 'git@github.com:acme/web-app.git', name: null},
      {url: null, name: 'docs'},
    ],
  });
});

test('failed clones show the reason and can be retried', async () => {
  const failed = {...project, repos: [{id: 9, name: 'app', path: '/p/shop/app', is_git: false, url: 'https://x.com/o/app.git', status: 'failed', error: 'fatal: repository not found'}]};
  const api = mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/projects': () => [200, [failed]],
    'POST /api/projects/5/repos/9/clone': () => [200, {...failed.repos[0], status: 'cloning', error: null}],
  });
  renderAt('/projects');
  expect(await screen.findByText('fatal: repository not found')).toBeInTheDocument();
  expect(screen.getByText('clone 失败')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', {name: '重试 clone app'}));
  await waitFor(() => expect(api.mock.calls.some(([u]) => u === '/api/projects/5/repos/9/clone')).toBe(true));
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
  expect(box).toHaveTextContent('@前端小王');

  await userEvent.click(screen.getByRole('button', {name: '成员'}));
  await userEvent.click((await screen.findAllByRole('button', {name: '配置 前端小王'}))[0]);
  const dialog = await screen.findByRole('dialog');
  const worktree = await within(dialog).findByRole('checkbox', {name: /独立工作区/});
  expect(worktree).toBeDisabled();
  await userEvent.click(within(dialog).getByRole('checkbox', {name: /\/p\/shop\/shop/}));
  expect(worktree).toBeEnabled();
  await userEvent.click(worktree);
  await userEvent.click(within(dialog).getByRole('button', {name: '保存'}));
  await waitFor(() => {
    const call = api.mock.calls.find(([u]) => u === '/api/chats/4/members/2/binding');
    expect(JSON.parse(String(call![1]!.body))).toEqual({repo_ids: [9], env_var_ids: [], env_groups: [], worktree: true});
  });
});

test('multi-bot group chat lets the user stop a specific bot or all bots', async () => {
  const twoBotGroup = {
    ...group,
    members: [
      ...group.members,
      {id: 3, user_id: null, bot_id: 8, name: '后端老张', avatar_url: '/b.png', added_by: 1, repo_ids: [], env_var_ids: []},
    ],
    busy_bot_ids: [7, 8],
    queued_bot_ids: [8],
  };
  const streamingMsg = {
    id: 10,
    chat_id: 4,
    user_id: null,
    bot_id: 7,
    sender_name: '前端小王',
    kind: 'text',
    content: '正在分析…',
    meta: {},
    status: 'streaming',
    created_at: '2026-11-07T00:00:00Z',
  };
  const interrupts: unknown[] = [];
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/chats': () => [200, [twoBotGroup]],
    'GET /api/chats/4': () => [200, twoBotGroup],
    'GET /api/chats/4/messages?limit=50': () => [200, [streamingMsg]],
    'POST /api/chats/4/read': () => [200, {}],
    'POST /api/chats/4/interrupt': (body) => {
      interrupts.push(body);
      return [204, null];
    },
  });
  renderAt('/chats/4');

  // Composer Stop button opens a per-bot menu when multiple bots are active.
  const stopBtn = await screen.findByRole('button', {name: '停止'});
  expect(stopBtn).toHaveAttribute('aria-haspopup', 'menu');
  await userEvent.click(stopBtn);

  const menu = await screen.findByRole('menu', {name: '选择要停止的 Bot'});
  expect(within(menu).getByText('正在工作…')).toBeInTheDocument();
  expect(within(menu).getByText('排队中')).toBeInTheDocument();

  // Clicking a single bot interrupts only that bot_id.
  await userEvent.click(within(menu).getByRole('menuitem', {name: /后端老张/}));
  await waitFor(() => expect(interrupts).toEqual([{bot_id: 8}]));
  expect(screen.queryByRole('menu', {name: '选择要停止的 Bot'})).not.toBeInTheDocument();

  // Re-open menu and choose "停止全部" to send empty body.
  await userEvent.click(stopBtn);
  const menu2 = await screen.findByRole('menu', {name: '选择要停止的 Bot'});
  await userEvent.click(within(menu2).getByRole('menuitem', {name: /停止全部（2）/}));
  await waitFor(() => expect(interrupts).toEqual([{bot_id: 8}, {}]));

  // Inline stop button next to a streaming bot message also stops that specific bot.
  await userEvent.click(screen.getByRole('button', {name: '停止 前端小王'}));
  await waitFor(() => expect(interrupts).toEqual([{bot_id: 8}, {}, {bot_id: 7}]));
});

test('single-bot active in group chat stops directly without opening a menu', async () => {
  const oneBusyGroup = {
    ...group,
    members: [
      ...group.members,
      {id: 3, user_id: null, bot_id: 8, name: '后端老张', avatar_url: '/b.png', added_by: 1, repo_ids: [], env_var_ids: []},
    ],
    busy_bot_ids: [7],
    queued_bot_ids: [],
  };
  const interrupts: unknown[] = [];
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/chats': () => [200, [oneBusyGroup]],
    'GET /api/chats/4': () => [200, oneBusyGroup],
    'GET /api/chats/4/messages?limit=50': () => [200, []],
    'POST /api/chats/4/read': () => [200, {}],
    'POST /api/chats/4/interrupt': (body) => {
      interrupts.push(body);
      return [204, null];
    },
  });
  renderAt('/chats/4');

  const stopBtn = await screen.findByRole('button', {name: '停止'});
  expect(stopBtn).not.toHaveAttribute('aria-haspopup');
  await userEvent.click(stopBtn);
  await waitFor(() => expect(interrupts).toEqual([{bot_id: 7}]));
  expect(screen.queryByRole('menu', {name: '选择要停止的 Bot'})).not.toBeInTheDocument();
});
