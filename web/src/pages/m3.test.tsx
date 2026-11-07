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
