import {screen, waitFor} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {afterEach, expect, test, vi} from 'vitest';

import {alice, mockApi, renderAt, tokenFor} from '../test-utils';
import type {Memory, MemoryList} from '../types';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const baseCommon = {
  'POST /api/auth/refresh': () => [200, tokenFor(alice)] as [number, unknown],
  'GET /api/chats': () => [200, []] as [number, unknown],
};

function makeMemory(patch: Partial<Memory> = {}): Memory {
  return {
    id: 1,
    scope: 'project',
    project_id: 10,
    bot_id: null,
    category: '架构决策',
    title: '数据库选型',
    content: '生产使用 Postgres，本地使用 SQLite',
    source: 'auto',
    created_by_name: null,
    created_at: '2026-11-22T01:00:00Z',
    updated_at: '2026-11-22T02:00:00Z',
    ...patch,
  };
}

test('group chat memory button lists, adds, edits, extracts and deletes project memories', async () => {
  vi.spyOn(window, 'confirm').mockReturnValue(true);
  let items: Memory[] = [makeMemory()];
  const listResp = (): MemoryList => ({
    scope: 'project',
    scope_label: '项目「Alpha」记忆',
    project_id: 10,
    bot_id: null,
    categories: ['架构决策', '项目约定', '其他'],
    items,
  });

  mockApi({
    ...baseCommon,
    'GET /api/chats/5': () => [
      200,
      {
        id: 5,
        kind: 'group',
        title: 'Alpha 研发',
        project_id: 10,
        project_name: 'Alpha',
        created_by: 1,
        updated_at: '2026-11-22T02:00:00Z',
        avatar_url: null,
        last_message: '',
        unread: 0,
        members: [
          {id: 1, user_id: 1, bot_id: null, name: 'Alice', avatar_url: null, harness: null, added_by: null, repo_ids: [], env_var_ids: []},
          {id: 2, user_id: null, bot_id: 3, name: 'Coder', avatar_url: null, harness: 'claude', added_by: 1, repo_ids: [], env_var_ids: []},
        ],
        busy_bot_ids: [],
      },
    ],
    'GET /api/chats/5/messages': () => [200, []],
    'POST /api/chats/5/read': () => [204],
    'GET /api/chats/5/memories': () => [200, listResp()],
    'POST /api/chats/5/memories': (body) => {
      const b = body as {title: string; content: string; category: string};
      const added = makeMemory({id: 2, title: b.title, content: b.content, category: b.category, source: 'manual', created_by_name: 'Alice'});
      items = [added, ...items];
      return [201, added];
    },
    'PATCH /api/memories/2': (body) => {
      const b = body as {title: string; content: string; category: string};
      items = items.map((m) => (m.id === 2 ? {...m, ...b} : m));
      return [200, items.find((m) => m.id === 2)];
    },
    'DELETE /api/memories/1': () => {
      items = items.filter((m) => m.id !== 1);
      return [204];
    },
    'POST /api/chats/5/memories/extract': () => {
      const extracted = makeMemory({id: 3, title: '部署约定', content: '使用 Docker Compose', source: 'auto'});
      items = [extracted, ...items];
      return [200, {added: 1, updated: 0, deleted: 0, items}];
    },
  });

  renderAt('/chats/5');
  await userEvent.click(await screen.findByRole('button', {name: '项目记忆'}));
  expect(await screen.findByText('数据库选型')).toBeInTheDocument();
  expect(screen.getByText('自动提炼')).toBeInTheDocument();

  // Add a manual memory.
  await userEvent.click(screen.getByRole('button', {name: '新增记忆'}));
  await userEvent.type(screen.getByLabelText('标题'), '包管理器');
  await userEvent.type(screen.getByLabelText('内容'), '前端统一用 pnpm');
  await userEvent.click(screen.getByRole('button', {name: '添加'}));
  expect(await screen.findByText('包管理器')).toBeInTheDocument();

  // Edit the new memory.
  await userEvent.click(screen.getByRole('button', {name: '编辑记忆 包管理器'}));
  const contentBox = screen.getByLabelText('内容');
  await userEvent.clear(contentBox);
  await userEvent.type(contentBox, '前端用 pnpm，后端用 uv');
  await userEvent.click(screen.getByRole('button', {name: '保存'}));
  expect(await screen.findByText('前端用 pnpm，后端用 uv')).toBeInTheDocument();

  // Trigger manual extraction.
  await userEvent.click(screen.getByRole('button', {name: '从对话提炼'}));
  expect(await screen.findByText(/新增 1 条/)).toBeInTheDocument();
  expect(await screen.findByText('部署约定')).toBeInTheDocument();

  // Delete an entry.
  await userEvent.click(screen.getByRole('button', {name: '删除记忆 数据库选型'}));
  await waitFor(() => expect(screen.queryByText('数据库选型')).not.toBeInTheDocument());
});

test('DM chat header opens personal bot memory modal', async () => {
  mockApi({
    ...baseCommon,
    'GET /api/chats/8': () => [
      200,
      {
        id: 8,
        kind: 'dm',
        title: 'Coder',
        project_id: null,
        project_name: null,
        created_by: 1,
        updated_at: '2026-11-22T02:00:00Z',
        avatar_url: null,
        last_message: '',
        unread: 0,
        members: [
          {id: 1, user_id: 1, bot_id: null, name: 'Alice', avatar_url: null, harness: null, added_by: null, repo_ids: [], env_var_ids: []},
          {id: 2, user_id: null, bot_id: 4, name: 'Coder', avatar_url: null, harness: 'claude', added_by: 1, repo_ids: [], env_var_ids: []},
        ],
        busy_bot_ids: [],
      },
    ],
    'GET /api/chats/8/messages': () => [200, []],
    'POST /api/chats/8/read': () => [204],
    'GET /api/chats/8/memories': () => [
      200,
      {
        scope: 'bot',
        scope_label: '与 Coder 的个人记忆',
        project_id: null,
        bot_id: 4,
        categories: ['用户偏好', '工作习惯'],
        items: [makeMemory({id: 9, scope: 'bot', project_id: null, bot_id: 4, category: '用户偏好', title: '回复风格', content: '结论先行', source: 'bot', created_by_name: 'Coder'})],
      },
    ],
  });

  renderAt('/chats/8');
  await userEvent.click(await screen.findByRole('button', {name: '个人记忆'}));
  expect(await screen.findByText('回复风格')).toBeInTheDocument();
  expect(screen.getByText('结论先行')).toBeInTheDocument();
  expect(screen.getByText('Bot 记录 · Coder')).toBeInTheDocument();
});

test('projects page lets members open and view project memories', async () => {
  mockApi({
    ...baseCommon,
    'GET /api/projects': () => [
      200,
      [
        {
          id: 10,
          owner_id: 2,
          owner_name: 'Bob',
          name: 'Alpha',
          description: '团队项目',
          path: '/srv/alpha',
          is_owner: false,
          danger_config: {},
          repos: [],
          created_at: '2026-11-22T00:00:00Z',
        },
      ],
    ],
    'GET /api/projects/10/memories': () => [
      200,
      {
        scope: 'project',
        scope_label: '项目「Alpha」记忆',
        project_id: 10,
        bot_id: null,
        categories: ['架构决策'],
        items: [makeMemory({title: '接口规范', content: '统一 JSON 响应'})],
      },
    ],
  });

  renderAt('/projects');
  await userEvent.click(await screen.findByRole('button', {name: 'Alpha 的项目记忆'}));
  expect(await screen.findByText('接口规范')).toBeInTheDocument();
  expect(screen.getByText('统一 JSON 响应')).toBeInTheDocument();
});

test('bot detail page displays personal DM memories for that bot', async () => {
  mockApi({
    ...baseCommon,
    'GET /api/bots/7': () => [
      200,
      {
        id: 7,
        owner_id: 2,
        owner_name: 'Bob',
        name: '前端小王',
        description: '写 React',
        harness: 'claude',
        model: null,
        effort: null,
        visibility: 'public',
        allow_reference: true,
        allow_edit: false,
        forked_from_id: null,
        system_kind: null,
        is_owner: false,
        can_edit: false,
        can_use: true,
        avatar_url: '/api/bots/7/avatar?v=0',
        extensions: [],
        danger_config: {},
        env_var_ids: null,
        has_api_key: null,
        account_id: null,
        email: null,
        smtp: null,
        created_at: '',
        updated_at: '',
      },
    ],
    'GET /api/harnesses': () => [200, []],
    'GET /api/extensions?scope=all': () => [200, []],
    'GET /api/env-vars': () => [200, []],
    'GET /api/accounts': () => [200, []],
    'GET /api/bots/7/schedules': () => [200, []],
    'GET /api/bots/7/memories': () => [
      200,
      {
        scope: 'bot',
        scope_label: '与 前端小王 的个人记忆',
        project_id: null,
        bot_id: 7,
        categories: ['用户偏好'],
        items: [makeMemory({id: 11, scope: 'bot', project_id: null, bot_id: 7, title: '组件风格', content: '优先函数组件'})],
      },
    ],
  });

  renderAt('/bots/7');
  expect(await screen.findByText('个人私聊记忆')).toBeInTheDocument();
  expect(await screen.findByText('组件风格')).toBeInTheDocument();
  expect(screen.getByText('优先函数组件')).toBeInTheDocument();
});
