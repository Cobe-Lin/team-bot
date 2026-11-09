import {fireEvent, screen, waitFor, within} from '@testing-library/react';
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
  created_at: '',
  updated_at: '',
};

test('skill market lists presets and forks one', async () => {
  const api = mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/extensions?scope=market': () => [200, [ext]],
    'GET /api/extensions/categories': () => [200, ['工具']],
    'POST /api/extensions/1/fork': () => [201, {...ext, id: 2, owner_id: 1, is_preset: false, can_edit: true}],
    'GET /api/extensions/2': () => [200, {...ext, id: 2, owner_id: 1, is_preset: false, can_edit: true, files: []}],
  });
  renderAt('/skills');
  expect(await screen.findByText('帮你写 skill')).toBeInTheDocument();
  expect(screen.getByText('Skill Creator')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', {name: 'Fork'}));
  await waitFor(() => expect(api.mock.calls.some(([u]) => u === '/api/extensions/1/fork')).toBe(true));
  expect(await screen.findByRole('button', {name: '保存信息'})).toBeInTheDocument();
});

test('pasting a SKILL.md imports it', async () => {
  const api = mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/extensions?scope=market': () => [200, []],
    'GET /api/extensions/categories': () => [200, []],
    'POST /api/extensions/import/paste': () => [201, {...ext, id: 3, owner_id: 1, notes: []}],
    'GET /api/extensions/3': () => [200, {...ext, id: 3, owner_id: 1, files: []}],
  });
  renderAt('/skills');
  await userEvent.click(await screen.findByRole('button', {name: '导入'}));
  await userEvent.click(screen.getByRole('tab', {name: '粘贴 SKILL.md'}));
  fireEvent.change(screen.getByLabelText('SKILL.md 内容'), {target: {value: '---\nname: a\n---'}});
  await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', {name: '导入'}));
  await waitFor(() => {
    const call = api.mock.calls.find(([u]) => u === '/api/extensions/import/paste');
    expect(JSON.parse(String(call![1]!.body))).toMatchObject({content: '---\nname: a\n---', visibility: 'private'});
  });
});

test('admins import several skills from local agent frameworks', async () => {
  const items = [
    {source: 'claude', source_label: 'Claude Code', kind: 'skill', name: 'review', description: '代码评审', imported_id: 7},
    {source: 'codex', source_label: 'Codex', kind: 'skill', name: 'billing', description: '账单查询', imported_id: null},
    {source: 'opencode', source_label: 'opencode', kind: 'skill', name: 'notes', description: '笔记', imported_id: null},
  ];
  const api = mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/extensions?scope=market': () => [200, []],
    'GET /api/extensions?scope=mine': () => [200, []],
    'GET /api/extensions/categories': () => [200, []],
    'GET /api/extensions/local': () => [200, items],
    'POST /api/extensions/import/local': (body) => [201, {...ext, id: 8, owner_id: 1, name: (body as {name: string}).name}],
  });
  renderAt('/skills');
  await userEvent.click(await screen.findByRole('button', {name: '导入'}));
  await userEvent.click(screen.getByRole('tab', {name: '本机框架'}));
  expect(await screen.findByText('Codex')).toBeInTheDocument();
  expect(screen.getByText('已导入')).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText('搜索本机 skill'), '账单');
  expect(screen.queryByText('review')).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('checkbox'));
  await userEvent.clear(screen.getByLabelText('搜索本机 skill'));
  await userEvent.click(screen.getAllByRole('checkbox')[2]);
  const dialog = screen.getByRole('dialog');
  await userEvent.click(within(dialog).getByRole('button', {name: '导入 2 项'}));
  await waitFor(() => {
    const bodies = api.mock.calls.filter(([u]) => u === '/api/extensions/import/local').map(([, o]) => JSON.parse(String(o!.body)));
    expect(bodies.map((b) => [b.source, b.name])).toEqual([
      ['codex', 'billing'],
      ['opencode', 'notes'],
    ]);
  });
});

test('select-all picks visible unimported items and a new category can be created inline', async () => {
  const items = [
    {source: 'claude', source_label: 'Claude Code', kind: 'skill', name: 'lark-im', description: '飞书消息', imported_id: null},
    {source: 'claude', source_label: 'Claude Code', kind: 'skill', name: 'lark-shared', description: '飞书认证', imported_id: null},
    {source: 'claude', source_label: 'Claude Code', kind: 'skill', name: 'review', description: '代码评审', imported_id: null},
  ];
  const api = mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/extensions?scope=market': () => [200, []],
    'GET /api/extensions?scope=mine': () => [200, []],
    'GET /api/extensions/categories': () => [200, ['编程']],
    'GET /api/extensions/local': () => [200, items],
    'POST /api/extensions/import/local': (body) => [201, {...ext, id: 8, owner_id: 1, name: (body as {name: string}).name}],
  });
  renderAt('/skills');
  await userEvent.click(await screen.findByRole('button', {name: '导入'}));
  await userEvent.click(screen.getByRole('tab', {name: '本机框架'}));
  await userEvent.type(await screen.findByLabelText('搜索本机 skill'), 'lark');
  await userEvent.click(screen.getByRole('button', {name: /全选搜索结果中未导入的 2 项/}));
  expect(screen.getByText('已选 2 项')).toBeInTheDocument();
  const dialog = screen.getByRole('dialog');
  await userEvent.click(within(dialog).getByRole('button', {name: '新建分类'}));
  await userEvent.type(within(dialog).getByLabelText('新分类名称'), '飞书{Enter}');
  expect(within(dialog).getByRole('button', {name: '飞书'})).toHaveAttribute('aria-pressed', 'true');
  await userEvent.click(within(dialog).getByRole('button', {name: '导入 2 项'}));
  await waitFor(() => {
    const bodies = api.mock.calls.filter(([u]) => u === '/api/extensions/import/local').map(([, o]) => JSON.parse(String(o!.body)));
    expect(bodies.map((b) => [b.name, b.category])).toEqual([
      ['lark-im', '飞书'],
      ['lark-shared', '飞书'],
    ]);
  });
});

test('local framework import is hidden from non-admins', async () => {
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor({...alice, is_admin: false})],
    'GET /api/extensions?scope=market': () => [200, []],
    'GET /api/extensions/categories': () => [200, []],
  });
  renderAt('/skills');
  await userEvent.click(await screen.findByRole('button', {name: '导入'}));
  expect(screen.queryByRole('tab', {name: '本机框架'})).not.toBeInTheDocument();
});

test('describing a need starts a skill-creator job', async () => {
  const job = {id: 5, prompt: '写周报', status: 'done', error: null, extension_id: null, created_at: '', finished_at: null};
  const api = mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/extensions?scope=market': () => [200, []],
    'GET /api/extensions/categories': () => [200, []],
    'POST /api/skill-jobs': () => [201, {...job, status: 'queued'}],
    'GET /api/skill-jobs/5': () => [200, {...job, log: 'ok', files: [{path: 'SKILL.md', size: 10}]}],
    'GET /api/skill-jobs/5/files/SKILL.md': () => [200, {path: 'SKILL.md', content: '---\nname: weekly\n---'}],
    'POST /api/skill-jobs/5/accept': () => [201, {...ext, id: 9, owner_id: 1}],
    'GET /api/extensions/9': () => [200, {...ext, id: 9, owner_id: 1, files: []}],
  });
  renderAt('/skills');
  await userEvent.click(await screen.findByRole('button', {name: '描述需求创建'}));
  await userEvent.type(screen.getByLabelText('需求描述'), '写周报');
  await userEvent.click(screen.getByRole('button', {name: '开始创建'}));
  expect(await screen.findByLabelText('文件内容 SKILL.md')).toHaveValue('---\nname: weekly\n---');
  await userEvent.click(screen.getByRole('button', {name: '保存为 Skill'}));
  await waitFor(() => expect(api.mock.calls.some(([u]) => u === '/api/skill-jobs/5/accept')).toBe(true));
});

test('env var form guesses sensitivity from the name and never shows values', async () => {
  const api = mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/env-vars': () => [
      200,
      [{id: 1, name: 'REGION', scope: 'user', project_id: null, sensitive: false, description: '', masked_value: '••••••1a', created_at: '', updated_at: ''}],
    ],
    'GET /api/projects': () => [200, []],
    'POST /api/env-vars': (body) => [201, body],
  });
  renderAt('/env');
  expect(await screen.findByText('••••••1a')).toBeInTheDocument();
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

const SHA = '1a2c79d4e6c4a2283dc2c614b6538cbe1ed5ca62';
const pinned = `https://github.com/acme/tools/tree/${SHA}/skills/deploy`;
const deployPreview = {
  url: pinned,
  commit: SHA,
  kind: 'skill',
  name: 'deploy',
  description: 'Deploy apps',
  files: [
    {path: 'SKILL.md', size: 40, script: false},
    {path: 'scripts/deploy.sh', size: 12, script: true},
  ],
  manifest: '---\nname: deploy\n---',
  notes: [],
  choices: [],
};

test('a pasted npx command is previewed, a skill chosen, then the pinned folder imported', async () => {
  const previews: string[] = [];
  const api = mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/extensions?scope=market': () => [200, []],
    'GET /api/extensions/categories': () => [200, []],
    'POST /api/extensions/import/preview': (raw) => {
      const body = raw as {source: string};
      previews.push(body.source);
      if (body.source === 'npx skills add acme/tools') {
        return [
          200,
          {
            ...deployPreview,
            url: null,
            files: [],
            choices: [{path: 'skills/deploy', name: 'deploy', description: 'Deploy apps', source: pinned}],
          },
        ];
      }
      return [200, deployPreview];
    },
    'POST /api/extensions/import/github': () => [201, {...ext, id: 4, owner_id: 1, notes: []}],
    'GET /api/extensions/4': () => [200, {...ext, id: 4, owner_id: 1, files: []}],
  });
  renderAt('/skills');
  await userEvent.click(await screen.findByRole('button', {name: '导入'}));
  await userEvent.click(screen.getByRole('tab', {name: 'GitHub / npm'}));
  const dialog = within(screen.getByRole('dialog'));
  fireEvent.change(dialog.getByLabelText('来源'), {target: {value: 'npx skills add acme/tools'}});
  expect(dialog.queryByRole('button', {name: '导入'})).not.toBeInTheDocument();
  await userEvent.click(dialog.getByRole('button', {name: '预览'}));
  await userEvent.click(await dialog.findByRole('button', {name: /deploy/}));
  expect(await dialog.findByText(/已固定到提交 1a2c79d/)).toBeInTheDocument();
  expect(dialog.getByText(/包含 1 个脚本文件/)).toBeInTheDocument();
  expect(previews).toEqual(['npx skills add acme/tools', pinned]);
  expect(api.mock.calls.some(([u]) => u === '/api/extensions/import/github')).toBe(false);

  await userEvent.click(dialog.getByRole('button', {name: '确认导入'}));
  await waitFor(() => {
    const call = api.mock.calls.find(([u]) => u === '/api/extensions/import/github');
    expect(JSON.parse(String(call![1]!.body))).toMatchObject({url: pinned});
  });
});

test('an npm package is previewed at a pinned version and imported by its source', async () => {
  const npmSource = 'npm:@acme/skills@1.2.0#skills/deploy';
  const api = mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/extensions?scope=market': () => [200, []],
    'GET /api/extensions/categories': () => [200, []],
    'POST /api/extensions/import/preview': () => [
      200,
      {
        ...deployPreview,
        url: 'https://www.npmjs.com/package/@acme/skills/v/1.2.0',
        source: npmSource,
        registry: 'npm',
        commit: null,
        version: '1.2.0',
      },
    ],
    'POST /api/extensions/import/github': () => [201, {...ext, id: 4, owner_id: 1, notes: []}],
    'GET /api/extensions/4': () => [200, {...ext, id: 4, owner_id: 1, files: []}],
  });
  renderAt('/skills');
  await userEvent.click(await screen.findByRole('button', {name: '导入'}));
  await userEvent.click(screen.getByRole('tab', {name: 'GitHub / npm'}));
  const dialog = within(screen.getByRole('dialog'));
  fireEvent.change(dialog.getByLabelText('来源'), {target: {value: 'npm i @acme/skills'}});
  await userEvent.click(dialog.getByRole('button', {name: '预览'}));
  expect(await dialog.findByText(/已固定到版本 1.2.0/)).toBeInTheDocument();
  await userEvent.click(dialog.getByRole('button', {name: '确认导入'}));
  await waitFor(() => {
    const call = api.mock.calls.find(([u]) => u === '/api/extensions/import/github');
    expect(JSON.parse(String(call![1]!.body))).toMatchObject({url: npmSource});
  });
});

test('searching open-source skills previews a hit', async () => {
  const hit = {
    source: 'acme/tools',
    skill: 'deploy',
    name: 'deploy',
    installs: 1234,
    ref: 'acme/tools@deploy',
    page_url: 'https://skills.sh/acme/tools/deploy',
    repo_url: 'https://github.com/acme/tools',
  };
  const api = mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/extensions?scope=market': () => [200, []],
    'GET /api/extensions/categories': () => [200, []],
    'POST /api/extensions/search': () => [200, {queries: ['deploy'], results: [hit]}],
    'POST /api/extensions/import/preview': () => [200, deployPreview],
  });
  renderAt('/skills');
  await userEvent.click(await screen.findByRole('button', {name: '导入'}));
  await userEvent.click(screen.getByRole('tab', {name: '查找开源'}));
  const dialog = within(screen.getByRole('dialog'));
  await userEvent.type(dialog.getByLabelText('想要什么样的 skill'), '帮我部署应用{Enter}');
  expect(await dialog.findByText('1,234 次安装')).toBeInTheDocument();
  expect(dialog.getByRole('link', {name: '在 skills.sh 查看 deploy'})).toHaveAttribute('href', hit.page_url);
  await userEvent.click(dialog.getByRole('button', {name: '预览'}));
  expect(await dialog.findByRole('button', {name: '确认导入'})).toBeInTheDocument();
  expect(screen.getByRole('tab', {name: 'GitHub / npm'})).toHaveAttribute('aria-selected', 'true');
  expect(dialog.getByLabelText('来源')).toHaveValue('acme/tools@deploy');
  const call = api.mock.calls.find(([u]) => u === '/api/extensions/import/preview');
  expect(JSON.parse(String(call![1]!.body))).toEqual({source: 'acme/tools@deploy'});
});
