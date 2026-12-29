import {screen, within} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {afterEach, expect, test, vi} from 'vitest';

import {alice, mockApi, renderAt, tokenFor} from '../test-utils';

afterEach(() => vi.unstubAllGlobals());

const failedGiteeProject = {
  id: 1,
  owner_id: 1,
  owner_name: 'Alice',
  name: 'onero-rua',
  description: '',
  path: '/home/ubuntu/.team-bot/projects/onero-rua',
  is_owner: true,
  danger_config: {},
  created_at: '2026-12-29T00:00:00Z',
  repos: [
    {
      id: 10,
      name: 'onero-rua',
      path: '/home/ubuntu/.team-bot/projects/onero-rua/onero-rua',
      is_git: false,
      url: 'git@gitee.com:switchbot/onero-rua.git',
      status: 'failed',
      error: 'git@gitee.com: Permission denied (publickey).\nfatal: Could not read from remote repository.',
    },
  ],
};

test('failed ssh clone shows inline guide, generates key, tests host, and retries clone', async () => {
  let keyExists = false;
  let testedHost = '';
  let retried = false;
  const pub = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKey team-bot@5090';

  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/projects': () => [200, [failedGiteeProject]],
    'GET /api/projects/ssh-key': () => [
      200,
      keyExists
        ? {exists: true, key_type: 'ssh-ed25519', public_key: pub, fingerprint: 'SHA256:testfp'}
        : {exists: false, key_type: null, public_key: null, fingerprint: null},
    ],
    'POST /api/projects/ssh-key': () => {
      keyExists = true;
      return [200, {exists: true, key_type: 'ssh-ed25519', public_key: pub, fingerprint: 'SHA256:testfp'}];
    },
    'POST /api/projects/ssh-key/test': (body) => {
      testedHost = String((body as {host: string}).host);
      return [200, {ok: true, host: testedHost, message: "Hi alice! You've successfully authenticated"}];
    },
    'POST /api/projects/1/repos/10/clone': () => {
      retried = true;
      return [200, {...failedGiteeProject.repos[0], status: 'cloning', error: null}];
    },
  });

  renderAt('/projects');
  expect(await screen.findByText(/服务器尚未获得/)).toBeInTheDocument();
  expect(screen.getByRole('link', {name: /前往 Gitee 添加公钥/})).toHaveAttribute(
    'href',
    'https://gitee.com/profile/sshkeys',
  );

  await userEvent.click(screen.getByRole('button', {name: '配置 SSH 公钥'}));
  const dialog = await screen.findByRole('dialog', {name: '服务器 SSH 公钥（拉取私有仓库）'});
  await userEvent.click(await within(dialog).findByRole('button', {name: '一键生成 SSH 密钥'}));
  expect(await within(dialog).findByText(pub)).toBeInTheDocument();
  expect(within(dialog).getByLabelText('测试主机')).toHaveValue('gitee.com');

  await userEvent.click(within(dialog).getByRole('button', {name: '测试连接'}));
  expect(await within(dialog).findByText(/已连通 gitee\.com/)).toBeInTheDocument();
  expect(testedHost).toBe('gitee.com');

  await userEvent.click(within(dialog).getByRole('button', {name: '重试 clone onero-rua'}));
  expect(retried).toBe(true);
});

test('shows live clone progress and supports shallow clone retry and creation', async () => {
  let retryBody: Record<string, unknown> | undefined;
  let addBody: Record<string, unknown> | undefined;

  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/projects': () => [
      200,
      [
        {
          ...failedGiteeProject,
          repos: [
            failedGiteeProject.repos[0],
            {
              id: 11,
              name: 'big-repo',
              path: '/home/ubuntu/.team-bot/projects/onero-rua/big-repo',
              is_git: false,
              url: 'git@gitee.com:switchbot/big-repo.git',
              status: 'cloning',
              error: null,
              clone_progress: {
                stage: '下载对象',
                percent: 42,
                detail: '5184/12345 · 117.20 MiB | 1.12 MiB/s',
                elapsed_seconds: 150,
                shallow: true,
              },
            },
          ],
        },
      ],
    ],
    'POST /api/projects/1/repos/10/clone': (body) => {
      retryBody = body as Record<string, unknown>;
      return [200, {...failedGiteeProject.repos[0], status: 'cloning', error: null}];
    },
    'POST /api/projects/1/repos': (body) => {
      addBody = body as Record<string, unknown>;
      return [
        201,
        {
          id: 12,
          name: 'fast',
          path: '/home/ubuntu/.team-bot/projects/onero-rua/fast',
          is_git: false,
          url: 'git@gitee.com:switchbot/fast.git',
          status: 'cloning',
          error: null,
        },
      ];
    },
  });

  renderAt('/projects');
  expect(await screen.findByText('浅克隆中')).toBeInTheDocument();
  expect(screen.getByText(/下载对象 42% · 5184\/12345 · 117\.20 MiB \| 1\.12 MiB\/s/)).toBeInTheDocument();
  expect(screen.getByText('已耗时 2m 30s')).toBeInTheDocument();

  await userEvent.click(screen.getByRole('button', {name: '浅克隆重试 onero-rua'}));
  expect(retryBody).toEqual({shallow: true});

  await userEvent.click(screen.getByRole('button', {name: '添加仓库'}));
  const dialog = await screen.findByRole('dialog', {name: '添加仓库到 onero-rua'});
  await userEvent.type(within(dialog).getByLabelText('仓库地址'), 'git@gitee.com:switchbot/fast.git');
  await userEvent.click(within(dialog).getByLabelText(/浅克隆/));
  await userEvent.click(within(dialog).getByRole('button', {name: '添加'}));
  expect(addBody).toEqual({url: 'git@gitee.com:switchbot/fast.git', name: null, shallow: true});
});
