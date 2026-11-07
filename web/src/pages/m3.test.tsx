import {screen, waitFor} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {afterEach, expect, test, vi} from 'vitest';

import {alice, mockApi, renderAt, tokenFor} from '../test-utils';

afterEach(() => vi.unstubAllGlobals());

const spec = {
  id: 1,
  owner_id: null,
  owner_name: null,
  title: '需求文档',
  category: '需求文档',
  description: '结构清晰',
  content: '# 规范正文',
  visibility: 'public',
  is_preset: true,
  can_edit: false,
  forked_from_id: null,
  created_at: '',
  updated_at: '',
};

test('spec market lists templates and forks one', async () => {
  const api = mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/specs?scope=market': () => [200, [spec]],
    'GET /api/specs/categories': () => [200, ['需求文档', '编程']],
    'POST /api/specs/1/fork': () => [201, {...spec, id: 2, owner_id: 1, is_preset: false, can_edit: true}],
  });
  renderAt('/specs');
  expect(await screen.findByText('结构清晰')).toBeInTheDocument();
  expect(screen.getByText('模板')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', {name: 'Fork'}));
  await waitFor(() => expect(api.mock.calls.some(([u]) => u === '/api/specs/1/fork')).toBe(true));
});

test('creating a spec posts the form', async () => {
  const api = mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/specs?scope=market': () => [200, []],
    'GET /api/specs/categories': () => [200, ['编程']],
    'POST /api/specs': (body) => [201, {...spec, ...(body as object), id: 3}],
  });
  renderAt('/specs');
  await userEvent.click(await screen.findByRole('button', {name: '新建规范'}));
  await userEvent.type(screen.getByLabelText('标题'), '我的规范');
  await userEvent.type(screen.getByLabelText('正文（Markdown）'), '内容');
  await userEvent.click(screen.getByRole('button', {name: '保存'}));
  await waitFor(() => {
    const call = api.mock.calls.find(([u, i]) => u === '/api/specs' && i?.method === 'POST');
    expect(JSON.parse(String(call![1]!.body))).toMatchObject({title: '我的规范', content: '内容', category: '编程'});
  });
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
