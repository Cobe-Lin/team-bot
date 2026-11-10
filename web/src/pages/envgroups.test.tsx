import {render, screen, waitFor, within} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {expect, test} from 'vitest';

import {alice, mockApi, renderAt, tokenFor} from '../test-utils';
import {EnvBindingPicker} from '../components/EnvBindingPicker';
import type {EnvVar} from '../types';

const envVar = (id: number, name: string, group = '', sensitive = false): EnvVar => ({
  id,
  name,
  group,
  sensitive,
  description: '',
  masked_value: '••••',
  scope: 'user',
  project_id: null,
  created_at: '2026-11-09T00:00:00Z',
  updated_at: '2026-11-09T00:00:00Z',
});

test('bulk paste previews, flags existing names and imports into a group', async () => {
  const api = mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/env-vars': () => [200, [envVar(1, 'DB_HOST', '订单库-生产'), envVar(2, 'GITHUB_TOKEN', '', true)]],
    'GET /api/projects': () => [200, []],
    'POST /api/env-vars/bulk': () => [200, {created: [envVar(3, 'DB_PASSWORD')], updated: [], skipped: ['DB_HOST']}],
  });
  renderAt('/env');

  // The list is folded by group.
  expect(await screen.findByRole('button', {name: /订单库-生产/})).toBeInTheDocument();
  expect(screen.getByRole('button', {name: /未分组/})).toBeInTheDocument();

  await userEvent.click(screen.getByRole('button', {name: '批量粘贴'}));
  const dialog = await screen.findByRole('dialog');
  await userEvent.click(within(dialog).getByRole('textbox', {name: /.env 内容/}));
  await userEvent.paste('# db\nexport DB_HOST=10.0.0.1\nDB_PASSWORD="s3 cret"\nnot a var');
  await userEvent.type(within(dialog).getByRole('combobox', {name: '分组'}), '订单库-生产');

  expect(within(dialog).getByText('已存在')).toBeInTheDocument();
  expect(within(dialog).getByText('新建')).toBeInTheDocument();
  expect(within(dialog).getByText(/第 4 行/)).toBeInTheDocument();
  expect(within(dialog).queryByText('s3 cret')).not.toBeInTheDocument();
  expect(within(dialog).getByRole('checkbox', {name: 'DB_PASSWORD 设为敏感'})).toBeChecked();
  expect(within(dialog).getByRole('checkbox', {name: 'DB_HOST 设为敏感'})).not.toBeChecked();

  await userEvent.click(within(dialog).getByRole('button', {name: '导入 1 个'}));
  await waitFor(() => {
    const call = api.mock.calls.find(([u]) => u === '/api/env-vars/bulk');
    expect(JSON.parse(String(call![1]!.body))).toEqual({
      items: [
        {name: 'DB_HOST', value: '10.0.0.1', sensitive: false},
        {name: 'DB_PASSWORD', value: 's3 cret', sensitive: true},
      ],
      project_id: null,
      group: '订单库-生产',
      overwrite: false,
    });
  });
  expect(await screen.findByText(/跳过 1 个/)).toBeInTheDocument();
});

test('checking a group locks its variables as bound with the group', async () => {
  let last: {ids: number[]; groups: string[]} | null = null;
  const vars = [envVar(1, 'DB_HOST', 'db'), envVar(2, 'DB_PASSWORD', 'db', true), envVar(3, 'OTHER')];
  const {rerender} = render(<EnvBindingPicker vars={vars} ids={[]} groups={[]} onChange={(n) => (last = n)} empty="none" />);
  await userEvent.click(screen.getByRole('checkbox', {name: '整组绑定 db'}));
  expect(last).toEqual({ids: [], groups: ['db']});

  rerender(<EnvBindingPicker vars={vars} ids={[]} groups={['db', 'gone']} onChange={(n) => (last = n)} empty="none" />);
  expect(screen.getByRole('checkbox', {name: /DB_PASSWORD/})).toBeChecked();
  expect(screen.getByRole('checkbox', {name: /DB_PASSWORD/})).toBeDisabled();
  expect(screen.getByRole('checkbox', {name: /OTHER/})).toBeEnabled();
  // A bound group with no variables left stays visible so it can be unbound.
  expect(screen.getByText('组内暂无变量')).toBeInTheDocument();
});
