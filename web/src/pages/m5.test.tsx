import {screen, waitFor} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {afterEach, expect, test, vi} from 'vitest';

import {alice, mockApi, renderAt, tokenFor} from '../test-utils';

afterEach(() => vi.unstubAllGlobals());

const bot = {
  id: 7,
  owner_id: 2,
  owner_name: 'Bob',
  name: '前端小王',
  description: '写 React',
  harness: 'claude',
  model: null,
  effort: null,
  visibility: 'public',
  allow_reference: false,
  forked_from_id: null,
  system_kind: null,
  is_owner: false,
  can_edit: false,
  can_use: false,
  avatar_url: '/api/bots/7/avatar?v=0',
  extensions: [],
  danger_config: {},
  env_var_ids: null,
  has_api_key: null,
  email: null,
  smtp: null,
  created_at: '',
  updated_at: '',
};

const harnesses = [
  {name: 'claude', label: 'Claude Code', available: true, version: '2.1', detail: null, models: [{id: 'opus', label: 'Opus'}], efforts: [], default_model: null, default_effort: null},
  {name: 'gemini', label: 'Gemini CLI', available: false, version: null, detail: null, models: [], efforts: [], default_model: null, default_effort: null},
];

const common = {
  'POST /api/auth/refresh': () => [200, tokenFor(alice)] as [number, unknown],
  'GET /api/harnesses': () => [200, harnesses] as [number, unknown],
  'GET /api/extensions?scope=all': () => [200, []] as [number, unknown],
  'GET /api/env-vars': () => [200, []] as [number, unknown],
  'GET /api/bots/danger-rules': () => [200, [{id: 'git_push', label: 'git push', description: '推送代码'}]] as [number, unknown],
  'GET /api/admin/settings/features': () => [200, {ai_avatar: false}] as [number, unknown],
};

test('bot market lists and forks a public bot', async () => {
  const api = mockApi({
    ...common,
    'GET /api/bots?scope=market': () => [200, [bot]],
    'POST /api/bots/7/fork': () => [201, {...bot, id: 8, is_owner: true, can_edit: true, owner_id: 1}],
    'GET /api/bots/8': () => [200, {...bot, id: 8, is_owner: true, can_edit: true, owner_id: 1, env_var_ids: [], has_api_key: false}],
  });
  renderAt('/bots');
  expect(await screen.findByText('写 React')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', {name: 'Fork'}));
  await waitFor(() => expect(api.mock.calls.some(([u]) => u === '/api/bots/7/fork')).toBe(true));
  expect(await screen.findByRole('heading', {name: /编辑/})).toBeInTheDocument();
});

test('creating a bot posts the form and disables unavailable harnesses', async () => {
  let posted: Record<string, unknown> = {};
  mockApi({
    ...common,
    'POST /api/bots': (body) => {
      posted = body as Record<string, unknown>;
      return [201, {...bot, id: 9, is_owner: true, can_edit: true}];
    },
    'GET /api/bots/9': () => [200, {...bot, id: 9, is_owner: true, can_edit: true, env_var_ids: [], has_api_key: false}],
  });
  renderAt('/bots/new');
  await screen.findByRole('option', {name: /Claude Code/});
  expect(screen.getByRole('option', {name: /Gemini CLI（未安装）/})).toBeDisabled();
  await userEvent.type(screen.getByLabelText('名称'), '小李');
  await userEvent.click(screen.getByRole('checkbox', {name: /git push/}));
  await userEvent.click(screen.getByRole('button', {name: '创建'}));
  await waitFor(() => expect(posted.name).toBe('小李'));
  expect(posted.danger_config).toEqual({disabled: ['git_push'], extra: []});
  expect(posted).not.toHaveProperty('api_key');
  // Claude credentials live on the 模型 page, so the bot has no key field.
  expect(screen.queryByLabelText('API Key（可选）')).not.toBeInTheDocument();
});

test('a legacy bot API key is flagged with a way to clear it', async () => {
  let patched: Record<string, unknown> | undefined;
  const mine = {...bot, id: 8, is_owner: true, can_edit: true, owner_id: 1, env_var_ids: [], has_api_key: true};
  mockApi({
    ...common,
    'GET /api/bots/8': () => [200, mine],
    'PATCH /api/bots/8': (body) => {
      patched = body as Record<string, unknown>;
      return [200, {...mine, has_api_key: false}];
    },
  });
  renderAt('/bots/8');
  expect(await screen.findByText(/还保存着旧的 API Key/)).toBeInTheDocument();
  expect(screen.queryByLabelText('API Key（可选）')).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', {name: '清除 API Key'}));
  await waitFor(() => expect(patched).toEqual({api_key: ''}));
  expect(screen.queryByText(/还保存着旧的 API Key/)).not.toBeInTheDocument();
});

test('allow_reference shows a credential warning', async () => {
  mockApi(common);
  renderAt('/bots/new');
  await userEvent.click(await screen.findByRole('checkbox', {name: /公开到 Bot 市场/}));
  await userEvent.click(screen.getByRole('checkbox', {name: /允许他人直接引用/}));
  expect(screen.getByText(/可能产生费用或泄露凭据/)).toBeInTheDocument();
});

test('bot editor filters reasoning efforts per selected model and clears unsupported ones', async () => {
  mockApi({
    ...common,
    'GET /api/harnesses': () => [
      200,
      [
        {
          name: 'antigravity',
          label: 'Antigravity',
          available: true,
          version: '1.6.4',
          detail: null,
          models: [
            {id: 'gemini-4-neon', label: 'Gemini Neon'},
            {id: 'gemini-4-carbon', label: 'Gemini Carbon'},
            {id: 'gemini-pro-orchestrator-neon', label: 'Orchestrator (Neon)'},
          ],
          efforts: [
            {id: 'low', label: 'Low'},
            {id: 'medium', label: 'Medium'},
            {id: 'high', label: 'High'},
            {id: 'xhigh', label: 'Extra'},
          ],
          model_efforts: {
            'gemini-4-neon': [
              {id: 'low', label: 'Low'},
              {id: 'medium', label: 'Medium'},
              {id: 'high', label: 'High'},
              {id: 'xhigh', label: 'Extra'},
            ],
            'gemini-4-carbon': [
              {id: 'low', label: 'Low'},
              {id: 'medium', label: 'Medium'},
              {id: 'high', label: 'High'},
            ],
            'gemini-pro-orchestrator-neon': [],
          },
          default_model: 'gemini-4-neon',
          default_effort: 'high',
        },
      ],
    ],
  });
  renderAt('/bots/new');
  await screen.findByRole('option', {name: /Antigravity/});
  await userEvent.selectOptions(screen.getByLabelText('Harness'), 'antigravity');
  const effortSelect = screen.getByLabelText('推理强度') as HTMLSelectElement;
  const modelSelect = screen.getByLabelText('模型') as HTMLSelectElement;

  // Default model (Neon) offers Extra; pick it.
  expect(Array.from(effortSelect.options).map((o) => o.value)).toEqual(['', 'low', 'medium', 'high', 'xhigh']);
  await userEvent.selectOptions(effortSelect, 'xhigh');
  expect(effortSelect.value).toBe('xhigh');

  // Switching to Carbon drops Extra and resets effort back to default.
  await userEvent.selectOptions(modelSelect, 'gemini-4-carbon');
  expect(Array.from(effortSelect.options).map((o) => o.value)).toEqual(['', 'low', 'medium', 'high']);
  expect(effortSelect.value).toBe('');

  // Switching to Orchestrator disables effort selection.
  await userEvent.selectOptions(modelSelect, 'gemini-pro-orchestrator-neon');
  expect(effortSelect).toBeDisabled();
  expect(effortSelect.options[0].textContent).toBe('该模型不支持调节');
});

const settingsOut = {
  image_api_base: null,
  image_api_key_set: false,
  image_model: null,
  feishu_app_id: null,
  feishu_app_secret_set: false,
};

test('admin settings saves without echoing the key', async () => {
  let put: Record<string, unknown> = {};
  mockApi({
    ...common,
    'GET /api/admin/settings': () => [200, settingsOut],
    'PUT /api/admin/settings': (body) => {
      put = body as Record<string, unknown>;
      return [200, {...settingsOut, image_api_base: 'http://x', image_api_key_set: true}];
    },
  });
  renderAt('/admin/settings');
  await userEvent.type(await screen.findByLabelText('接口地址'), 'http://x');
  await userEvent.type(screen.getByLabelText('API Key'), 'secret');
  // The image card's save is the first of the two cards on the page.
  await userEvent.click(screen.getAllByRole('button', {name: '保存'})[0]);
  await waitFor(() => expect(put.image_api_key).toBe('secret'));
  expect(await screen.findByPlaceholderText('已设置（留空保持不变）')).toHaveValue('');
});

test('admins test the image API with unsaved form values', async () => {
  let sent: Record<string, unknown> = {};
  mockApi({
    ...common,
    'GET /api/admin/settings': () => [
      200,
      {...settingsOut, image_api_base: 'http://saved', image_api_key_set: true, image_model: 'm'},
    ],
    'POST /api/admin/settings/image/test': (body) => {
      sent = body as Record<string, unknown>;
      return sent.image_api_key === 'bad'
        ? [200, {ok: false, error: 'HTTP 401：invalid', hint: 'Key 无效或没有这个模型的权限。', elapsed_ms: 300, format: null, size: null, preview: null}]
        : [200, {ok: true, error: null, hint: null, elapsed_ms: 4200, format: 'png', size: 2048, preview: 'data:image/png;base64,AA=='}];
    },
  });
  renderAt('/admin/settings');
  await userEvent.click((await screen.findAllByRole('button', {name: '测试连接'}))[0]);
  expect(await screen.findByText(/连接正常，用时 4.2 秒/)).toBeInTheDocument();
  expect(sent).toEqual({image_api_base: 'http://saved', image_model: 'm'});
  expect(screen.getByAltText('测试生成的图片')).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText('API Key'), 'bad');
  await userEvent.click(screen.getAllByRole('button', {name: '测试连接'})[0]);
  expect(await screen.findByText(/连接失败：HTTP 401/)).toBeInTheDocument();
  expect(sent.image_api_key).toBe('bad');
  expect(screen.getByText('Key 无效或没有这个模型的权限。')).toBeInTheDocument();
});

test('admins configure and test the Feishu meeting credentials', async () => {
  let put: Record<string, unknown> = {};
  let tested: Record<string, unknown> | undefined;
  mockApi({
    ...common,
    'GET /api/admin/settings': () => [200, settingsOut],
    'PUT /api/admin/settings': (body) => {
      put = body as Record<string, unknown>;
      return [200, {...settingsOut, feishu_app_id: 'cli_x', feishu_app_secret_set: true}];
    },
    'POST /api/admin/settings/feishu/test': (body) => {
      tested = body as Record<string, unknown>;
      return tested.feishu_app_secret
        ? [200, {ok: true, error: null, hint: null, elapsed_ms: 300, app_name: 'team-bot 会议'}]
        : [200, {ok: false, error: 'app_id invalid', hint: 'App ID 或 App Secret 不正确，去飞书开放平台的应用「凭证与基础信息」页核对。', elapsed_ms: 200, app_name: null}];
    },
  });
  renderAt('/admin/settings');
  await userEvent.type(await screen.findByLabelText('App ID'), 'cli_x');
  await userEvent.click(screen.getAllByRole('button', {name: '测试连接'})[1]);
  expect(await screen.findByText(/App ID 或 App Secret 不正确/)).toBeInTheDocument();

  await userEvent.type(screen.getByLabelText('App Secret'), 'leak-me');
  await userEvent.click(screen.getAllByRole('button', {name: '测试连接'})[1]);
  expect(await screen.findByText(/连接正常，用时 0.3 秒，应用「team-bot 会议」/)).toBeInTheDocument();

  await userEvent.click(screen.getAllByRole('button', {name: '保存'})[1]);
  await waitFor(() => expect(put).toEqual({feishu_app_id: 'cli_x', feishu_app_secret: 'leak-me'}));
  expect(await screen.findByPlaceholderText('已设置（留空保持不变）')).toHaveValue('');
});

test('admins edit a system bot persona and its own runtime', async () => {
  let patched: Record<string, unknown> = {};
  const sys = {...bot, id: 3, owner_id: null, owner_name: null, system_kind: 'bot_creator', can_edit: true, can_use: true};
  mockApi({
    ...common,
    'GET /api/bots/3': () => [200, sys],
    'PATCH /api/bots/3': (body) => {
      patched = body as Record<string, unknown>;
      return [200, {...sys, ...(body as object)}];
    },
  });
  renderAt('/bots/3');
  expect(await screen.findByRole('button', {name: '恢复默认'})).toBeInTheDocument();
  expect(screen.queryByText('邮件')).not.toBeInTheDocument();
  expect(screen.queryByText('分享')).not.toBeInTheDocument();
  expect(screen.getByLabelText('Harness')).toBeInTheDocument();
  expect(screen.queryByLabelText('API Key（可选）')).not.toBeInTheDocument();
  await userEvent.clear(screen.getByLabelText('名称'));
  await userEvent.type(screen.getByLabelText('名称'), '造物主');
  await userEvent.click(screen.getByRole('button', {name: '保存'}));
  await waitFor(() => expect(patched.name).toBe('造物主'));
  expect(Object.keys(patched).sort()).toEqual(['account_id', 'danger_config', 'description', 'effort', 'extension_ids', 'harness', 'model', 'name']);
});

test('a generated avatar is only a preview until the user applies it', async () => {
  const mine = {...bot, id: 8, is_owner: true, can_edit: true, owner_id: 1, env_var_ids: [], has_api_key: false};
  const api = mockApi({
    ...common,
    'GET /api/admin/settings/features': () => [200, {ai_avatar: true}],
    'GET /api/bots/8': () => [200, mine],
    'POST /api/bots/8/avatar/generate': () => [200, {preview: 'data:image/png;base64,AAAA'}],
    'DELETE /api/bots/8/avatar/pending': () => [204, null],
    'POST /api/bots/8/avatar/apply': () => [200, {...mine, avatar_url: '/api/bots/8/avatar?v=1'}],
  });
  const called = (path: string) => api.mock.calls.some(([u]) => u === path);
  renderAt('/bots/8');
  await userEvent.click(await screen.findByRole('button', {name: /AI 生成/}));
  expect(await screen.findByRole('img', {name: '生成的头像预览'})).toHaveAttribute('src', 'data:image/png;base64,AAAA');
  expect(called('/api/bots/8/avatar/apply')).toBe(false);

  await userEvent.click(screen.getByRole('button', {name: '放弃'}));
  expect(screen.queryByRole('img', {name: '生成的头像预览'})).not.toBeInTheDocument();
  await waitFor(() => expect(called('/api/bots/8/avatar/pending')).toBe(true));
  expect(called('/api/bots/8/avatar/apply')).toBe(false);

  await userEvent.click(screen.getByRole('button', {name: /AI 生成/}));
  await userEvent.click(await screen.findByRole('button', {name: '使用这张头像'}));
  await waitFor(() => expect(called('/api/bots/8/avatar/apply')).toBe(true));
  await waitFor(() => expect(screen.queryByRole('img', {name: '生成的头像预览'})).not.toBeInTheDocument());
});

test('the bot editor lists only enabled skills and adds more from a picker', async () => {
  let patched: Record<string, unknown> = {};
  const ext = (id: number, name: string, description: string) => ({
    id,
    owner_id: 1,
    owner_name: 'Alice',
    kind: 'skill',
    name,
    title: name,
    description,
    category: '',
    visibility: 'private',
    source: 'created',
    source_url: null,
  });
  const exts = [ext(1, 'review', '代码评审'), ext(2, 'billing', '账单查询'), ext(3, 'notes', '笔记')];
  const mine = {
    ...bot,
    id: 8,
    is_owner: true,
    can_edit: true,
    owner_id: 1,
    env_var_ids: [],
    has_api_key: false,
    extensions: [{id: 1, kind: 'skill', name: 'review', title: 'review'}],
  };
  mockApi({
    ...common,
    'GET /api/extensions?scope=all': () => [200, exts],
    'GET /api/bots/8': () => [200, mine],
    'PATCH /api/bots/8': (body) => {
      patched = body as Record<string, unknown>;
      return [200, mine];
    },
  });
  renderAt('/bots/8');
  const list = await screen.findByRole('list', {name: '已启用的Skill'});
  expect(list).toHaveTextContent('review');
  expect(screen.queryByText('billing')).not.toBeInTheDocument();

  await userEvent.click(screen.getByRole('button', {name: '添加Skill'}));
  expect(screen.queryByRole('button', {name: '添加 review'})).not.toBeInTheDocument();
  await userEvent.type(screen.getByLabelText('搜索Skill'), '账单');
  expect(screen.queryByRole('button', {name: '添加 notes'})).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', {name: '添加 billing'}));
  expect(list).toHaveTextContent('billing');
  await userEvent.click(screen.getByRole('button', {name: '移除 review'}));
  expect(list).not.toHaveTextContent('review');

  await userEvent.click(screen.getByRole('button', {name: '保存'}));
  await waitFor(() => expect(patched.extension_ids).toEqual([2]));
});

test('plugins the harness cannot load are disabled and dropped on a harness switch', async () => {
  let patched: Record<string, unknown> = {};
  const plugin = {
    id: 5,
    owner_id: 1,
    owner_name: 'Alice',
    kind: 'plugin',
    name: 'reviewers',
    title: 'reviewers',
    description: '评审子代理',
    category: '',
    visibility: 'private',
    source: 'bot',
    source_url: null,
    components: {agents: 2},
    harnesses: ['claude', 'codebuddy'],
  };
  const mine = {
    ...bot,
    id: 9,
    harness: 'claude',
    is_owner: true,
    can_edit: true,
    owner_id: 1,
    env_var_ids: [],
    has_api_key: false,
    extensions: [{id: 5, kind: 'plugin', name: 'reviewers', title: 'reviewers'}],
  };
  mockApi({
    ...common,
    'GET /api/harnesses': () => [200, [...harnesses, {...harnesses[0], name: 'codex', label: 'Codex'}]],
    'GET /api/extensions?scope=all': () => [200, [plugin]],
    'GET /api/bots/9': () => [200, mine],
    'PATCH /api/bots/9': (body) => {
      patched = body as Record<string, unknown>;
      return [200, mine];
    },
  });
  renderAt('/bots/9');
  const list = await screen.findByRole('list', {name: '已启用的插件'});
  expect(list).toHaveTextContent('reviewers');
  await userEvent.selectOptions(screen.getByLabelText('Harness'), 'codex');
  expect(screen.queryByRole('list', {name: '已启用的插件'})).not.toBeInTheDocument();
  expect(screen.getByText(/codex 不能加载插件 reviewers/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', {name: '添加插件'}));
  expect(screen.getByRole('button', {name: '添加 reviewers'})).toBeDisabled();
  await userEvent.click(screen.getByRole('button', {name: '保存'}));
  await waitFor(() => expect(patched.extension_ids).toEqual([]));
});

test('the 后台助手 only shows its runtime', async () => {
  let patched: Record<string, unknown> = {};
  const tool = {...bot, id: 4, name: '后台助手', owner_id: null, owner_name: null, system_kind: 'tool', can_edit: true, can_use: false};
  mockApi({
    ...common,
    'GET /api/bots/4': () => [200, tool],
    'PATCH /api/bots/4': (body) => {
      patched = body as Record<string, unknown>;
      return [200, {...tool, ...(body as object)}];
    },
  });
  renderAt('/bots/4');
  expect(await screen.findByText(/它不参与聊天，只需要设置运行方式/)).toBeInTheDocument();
  expect(screen.getByLabelText('当前运行方式')).toBeInTheDocument();
  expect(screen.getByRole('heading', {name: '运行方式'})).toBeInTheDocument();
  for (const gone of ['人设与职责', 'Skill 与插件', '危险操作', '邮件', '分享']) {
    expect(screen.queryByRole('heading', {name: gone})).not.toBeInTheDocument();
  }
  expect(screen.queryByRole('button', {name: '恢复默认'})).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', {name: '保存'}));
  await waitFor(() => expect(Object.keys(patched).sort()).toEqual(['account_id', 'effort', 'harness', 'model', 'name']));
});
