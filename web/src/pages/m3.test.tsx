import {screen, waitFor} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {afterEach, expect, test, vi} from 'vitest';

import {alice, mockApi, renderAt, tokenFor} from '../test-utils';

afterEach(() => vi.unstubAllGlobals());

const ext = {
  id: 1,
  owner_id: null,
  owner_name: null,
  kind: 'skill',
  name: 'skill-creator',
  title: 'Skill Creator',
  description: '帮你写 skill',
  category: '工具',
  visibility: 'public',
  source: 'preset',
  source_url: null,
  is_preset: true,
  can_edit: false,
  forked_from_id: null,
  notes: [],
  components: {skills: 1},
  harnesses: null,
  created_at: '',
  updated_at: '',
};
const plugin = {
  ...ext,
  id: 2,
  owner_id: 1,
  owner_name: 'Alice',
  kind: 'plugin',
  name: 'reviewers',
  title: 'reviewers',
  description: '评审子代理',
  source: 'bot',
  is_preset: false,
  can_edit: true,
  components: {agents: 2, commands: 1},
  harnesses: ['claude', 'codebuddy'],
};

test('the market only lists installed skills and plugins, with no import or create entry', async () => {
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/extensions?scope=all&kind=skill': () => [200, [ext]],
    'GET /api/extensions?scope=all&kind=plugin': () => [200, [plugin]],
    'GET /api/extensions/categories': () => [200, ['工具']],
  });
  renderAt('/skills');
  expect(await screen.findByText('帮你写 skill')).toBeInTheDocument();
  for (const gone of [/导入/, /描述需求创建/, /Fork/]) {
    expect(screen.queryByRole('button', {name: gone})).not.toBeInTheDocument();
  }
  await userEvent.click(screen.getByRole('tab', {name: /插件/}));
  expect(await screen.findByText('评审子代理')).toBeInTheDocument();
  expect(screen.getByText('2 个子代理 · 1 个命令')).toBeInTheDocument();
  expect(screen.getByText('codebuddy')).toBeInTheDocument();
  expect(screen.getByRole('button', {name: '删除 reviewers'})).toBeInTheDocument();
});

test('the Skill 助手 button opens a chat with the system bot', async () => {
  const api = mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/extensions?scope=all&kind=skill': () => [200, []],
    'GET /api/extensions/categories': () => [200, []],
    'GET /api/bots?scope=usable': () => [200, [{id: 4, name: 'Skill 助手', system_kind: 'skill_bot'}]],
    'POST /api/chats': () => [201, {id: 9}],
    'GET /api/chats': () => [200, []],
    'GET /api/chats/9': () => [404, {detail: 'x'}],
  });
  renderAt('/skills');
  await userEvent.click(await screen.findByRole('button', {name: /Skill 助手/}));
  await waitFor(() => {
    const call = api.mock.calls.find(([u, i]) => u === '/api/chats' && i?.method === 'POST');
    expect(JSON.parse(String(call![1]!.body))).toEqual({bot_id: 4});
  });
});

test('env var form guesses sensitivity from the name and shows only plain values', async () => {
  const api = mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/env-vars': () => [
      200,
      [{id: 1, name: 'REGION', scope: 'user', project_id: null, sensitive: false, description: '', masked_value: '••••••1a', value: 'us-east-1a', created_at: '', updated_at: ''}],
    ],
    'GET /api/projects': () => [200, []],
    'POST /api/env-vars': (body) => [201, body],
  });
  renderAt('/env');
  expect(await screen.findByText('us-east-1a')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', {name: '新建变量'}));
  await userEvent.type(screen.getByLabelText('名称'), 'DB_PASSWORD');
  expect(screen.getByRole('checkbox', {name: /敏感变量/})).toBeChecked();
  await userEvent.type(screen.getByLabelText('值'), 'hunter2');
  await userEvent.click(screen.getByRole('button', {name: '保存'}));
  await waitFor(() => {
    const call = api.mock.calls.find(([u, i]) => u === '/api/env-vars' && i?.method === 'POST');
    expect(JSON.parse(String(call![1]!.body))).toMatchObject({name: 'DB_PASSWORD', sensitive: true, project_id: null});
  });
});

