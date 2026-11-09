import {screen, waitFor} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {expect, test} from 'vitest';

import {alice, mockApi, renderAt, tokenFor} from '../test-utils';
import type {Harness, HarnessInstall} from '../types';

const base = {
  models: [],
  efforts: [],
  default_model: null,
  default_effort: null,
};

function harness(over: Partial<Harness>): Harness {
  return {
    name: 'claude',
    label: 'Claude Code',
    available: true,
    version: '2.1',
    detail: null,
    ...base,
    ...over,
  };
}

test('admins install a missing harness and see the next step', async () => {
  let installed = false;
  let polls = 0;
  const job = (status: HarnessInstall['status']): HarnessInstall => ({
    name: 'gemini',
    command: 'npm install -g @google/gemini-cli',
    status,
    log: ['$ npm install -g @google/gemini-cli', 'added 1 package'],
    error: null,
    started_at: 1,
    finished_at: status === 'running' ? null : 2,
  });
  const list = () => [
    harness({
      name: 'opencode',
      label: 'OpenCode',
      available: false,
      version: null,
      found: true,
      detail: '找到了 /opt/homebrew/bin/opencode，但 `opencode --version` 10 秒内没有响应',
      install_command: null,
    }),
    harness({login_hint: '运行一次 claude 登录。'}),
    harness({
      name: 'gemini',
      label: 'Gemini CLI',
      available: installed,
      version: installed ? '0.67.0' : null,
      install_command: 'npm install -g @google/gemini-cli',
      login_hint: '在服务器终端运行一次 gemini 用 Google 账号登录。',
    }),
  ];
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/chats': () => [200, []],
    'GET /api/admin/settings': () => [
      200,
      {
        image_api_base: null,
        image_api_key_set: false,
        image_model: null,
        tool_harness: 'claude',
        tool_model: null,
      },
    ],
    'GET /api/harnesses': () => [200, list()],
    'POST /api/harnesses/gemini/install': () => [202, job('running')],
    'GET /api/harnesses/gemini/install': () => {
      polls += 1;
      installed = polls > 1;
      return [200, job(installed ? 'succeeded' : 'running')];
    },
  });
  renderAt('/admin/settings');
  expect(await screen.findByText('npm install -g @google/gemini-cli')).toBeInTheDocument();
  // Claude's login lives on the 模型账号 page, not in a server hint.
  expect(screen.queryByText('首次使用：运行一次 claude 登录。')).not.toBeInTheDocument();
  expect(screen.getAllByRole('link', {name: '模型账号'})[0]).toHaveAttribute('href', '/accounts');
  await userEvent.click(screen.getByRole('button', {name: '安装'}));
  expect(await screen.findByRole('button', {name: '安装中…'})).toBeDisabled();
  expect(screen.getByText(/正在安装/)).toBeInTheDocument();
  expect(await screen.findByText('安装完成', {}, {timeout: 5000})).toBeInTheDocument();
  expect(screen.getByText('下一步：在服务器终端运行一次 gemini 用 Google 账号登录。')).toBeInTheDocument();
  await waitFor(() => expect(screen.getByText('0.67.0')).toBeInTheDocument());
  expect(screen.queryByRole('button', {name: '安装'})).not.toBeInTheDocument();
}, 10000);

test('non-admins are told to ask an admin', async () => {
  const bob = {...alice, id: 2, is_admin: false};
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(bob)],
    'GET /api/chats': () => [200, []],
    'GET /api/harnesses': () => [
      200,
      [
        harness({}),
        harness({
          name: 'gemini',
          label: 'Gemini CLI',
          available: false,
          version: null,
          install_command: 'npm install -g @google/gemini-cli',
        }),
      ],
    ],
    'GET /api/extensions': () => [200, []],
    'GET /api/env': () => [200, []],
  });
  renderAt('/bots/new');
  expect(await screen.findByText(/还有 1 个 Harness 未安装（Gemini CLI）/)).toBeInTheDocument();
  expect(screen.getByText(/请管理员在「系统设置」里安装/)).toBeInTheDocument();
  await userEvent.selectOptions(screen.getByLabelText('Harness'), 'gemini');
  expect(await screen.findByText(/服务器上还没有安装 Gemini CLI/)).toBeInTheDocument();
  expect(screen.queryByRole('button', {name: /安装 Gemini CLI/})).not.toBeInTheDocument();
});
