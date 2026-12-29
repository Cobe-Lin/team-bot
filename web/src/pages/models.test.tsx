import {screen, waitFor, within} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {afterEach, expect, test, vi} from 'vitest';

import {alice, mockApi, renderAt, tokenFor} from '../test-utils';

afterEach(() => vi.unstubAllGlobals());

const account = (over: object) => ({
  id: 1,
  harness: 'claude',
  name: '小王的 Max',
  kind: 'subscription',
  base_url: null,
  model: null,
  is_default: false,
  note: '',
  masked_secret: '••••••en',
  logged_in: true,
  status: 'unknown',
  status_detail: '',
  checked_at: null,
  bot_count: 0,
  created_by_name: 'Bob',
  updated_by_name: 'Bob',
  can_delete: false,
  created_at: '2026-11-09T00:00:00Z',
  updated_at: '2026-11-09T00:00:00Z',
  ...over,
});

test('add a claude relay account as the default', async () => {
  let sent: Record<string, unknown> | undefined;
  let list = [account({})];
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/accounts': () => [200, list],
    'POST /api/accounts': (body) => {
      sent = body as Record<string, unknown>;
      const created = account({id: 2, ...sent, is_default: true, masked_secret: '••••••xy'});
      list = [...list, created];
      return [201, created];
    },
  });
  // The old /accounts link still works.
  renderAt('/accounts');
  expect(await screen.findByText('小王的 Max')).toBeInTheDocument();
  // Bob created it and Alice is not admin here, so it cannot be deleted.
  expect(screen.queryByRole('button', {name: '删除'})).not.toBeInTheDocument();

  await userEvent.click(screen.getByRole('button', {name: '添加 Claude Code 账号'}));
  const dialog = screen.getByRole('dialog', {name: '添加账号'});
  expect(within(dialog).getByLabelText('Harness')).toHaveValue('claude');
  await userEvent.selectOptions(within(dialog).getByLabelText('类型'), 'api_key');
  await userEvent.type(within(dialog).getByLabelText('名称'), '中转');
  await userEvent.type(within(dialog).getByLabelText('API Key'), 'sk-relay');
  await userEvent.type(within(dialog).getByLabelText('中转地址（可选）'), 'https://relay.test');
  await userEvent.click(within(dialog).getByLabelText(/设为默认/));
  await userEvent.click(within(dialog).getByRole('button', {name: '保存'}));

  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(sent).toEqual({
    harness: 'claude',
    kind: 'api_key',
    name: '中转',
    note: '',
    is_default: true,
    secret: 'sk-relay',
    base_url: 'https://relay.test',
    model: null,
  });
  expect(await screen.findByText('中转')).toBeInTheDocument();
  expect(screen.getByText('默认')).toBeInTheDocument();
});

test('codex device login shows the code and finishes', async () => {
  let polls = 0;
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/accounts': () => [200, [account({id: 3, harness: 'codex', name: 'Codex 号', masked_secret: null, logged_in: false})]],
    'POST /api/accounts/3/login': () => [200, {status: 'running', url: 'https://auth.openai.com/codex/device', code: 'ABCD-12345', message: ''}],
    'GET /api/accounts/3/login': () => {
      polls += 1;
      return [200, {status: 'done', url: null, code: null, message: '登录成功'}];
    },
  });
  renderAt('/models');
  expect(await screen.findByText('未登录')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', {name: '登录'}));
  expect(await screen.findByText('ABCD-12345')).toBeInTheDocument();
  expect(screen.getByRole('link', {name: /auth\.openai\.com/})).toHaveAttribute('href', 'https://auth.openai.com/codex/device');
  expect(await screen.findByText(/登录成功/, undefined, {timeout: 4000})).toBeInTheDocument();
  expect(polls).toBeGreaterThan(0);
});

test('zcode subscription needs no secret and logs in through a link', async () => {
  let sent: Record<string, unknown> | undefined;
  let list: object[] = [];
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/harnesses': () => [200, []],
    'GET /api/accounts': () => [200, list],
    'POST /api/accounts': (body) => {
      sent = body as Record<string, unknown>;
      const created = account({id: 5, ...sent, masked_secret: null, logged_in: false});
      list = [created];
      return [201, created];
    },
    'POST /api/accounts/5/login': () => [200, {status: 'running', url: 'https://zcode.z.ai/oauth?x=1', code: null, message: ''}],
    'GET /api/accounts/5/login': () => [200, {status: 'running', url: 'https://zcode.z.ai/oauth?x=1', code: null, message: ''}],
    'DELETE /api/accounts/5/login': () => [204, null],
  });
  renderAt('/models');
  await userEvent.click(await screen.findByRole('button', {name: '添加 ZCode 账号'}));
  const dialog = screen.getByRole('dialog', {name: '添加账号'});
  expect(within(dialog).getByLabelText('Harness')).toHaveValue('zcode');
  expect(within(dialog).getByLabelText('类型')).toHaveValue('subscription');
  await userEvent.selectOptions(within(dialog).getByLabelText('平台'), 'bigmodel');
  expect(within(dialog).queryByLabelText('API Key')).not.toBeInTheDocument();
  expect(within(dialog).getByText(/智谱 BigModel 账号登录/)).toBeInTheDocument();
  await userEvent.type(within(dialog).getByLabelText('名称'), '小李的 GLM');
  await userEvent.click(within(dialog).getByRole('button', {name: '保存'}));

  // Saving an unlogged subscription opens the login dialog straight away.
  const login = await screen.findByRole('dialog', {name: '登录 ZCode：小李的 GLM'});
  expect(sent).toEqual({
    harness: 'zcode',
    kind: 'subscription',
    name: '小李的 GLM',
    note: '',
    is_default: false,
    region: 'bigmodel',
    model: null,
  });
  expect(await within(login).findByRole('link', {name: /zcode\.z\.ai/})).toHaveAttribute('href', 'https://zcode.z.ai/oauth?x=1');
  expect(within(login).queryByRole('button', {name: '复制'})).not.toBeInTheDocument();
});

test('codebuddy only offers API keys and sends the edition', async () => {
  let sent: Record<string, unknown> | undefined;
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/harnesses': () => [
      200,
      [{name: 'codebuddy', label: 'CodeBuddy', available: false, version: null, detail: null, models: [], efforts: [], default_model: null, default_effort: null}],
    ],
    'GET /api/accounts': () => [200, []],
    'POST /api/accounts': (body) => {
      sent = body as Record<string, unknown>;
      return [201, account({id: 6, ...sent})];
    },
  });
  renderAt('/models');
  const card = await screen.findByText('CodeBuddy（WorkBuddy）');
  expect(within(card.closest('[id^="harness-"]') as HTMLElement).getByText('未安装')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', {name: '添加 CodeBuddy（WorkBuddy） 账号'}));
  const dialog = screen.getByRole('dialog', {name: '添加账号'});
  expect(within(dialog).getByLabelText('Harness')).toHaveValue('codebuddy');
  const kind = within(dialog).getByLabelText('类型');
  expect(kind).toHaveValue('api_key');
  expect(within(kind).getAllByRole('option')).toHaveLength(1);
  await userEvent.selectOptions(within(dialog).getByLabelText('版本'), 'internal');
  await userEvent.type(within(dialog).getByLabelText('名称'), 'CB Key');
  await userEvent.type(within(dialog).getByLabelText('API Key'), 'cb-key');
  await userEvent.click(within(dialog).getByRole('button', {name: '保存'}));
  await waitFor(() => expect(sent).toBeDefined());
  expect(sent).toEqual({
    harness: 'codebuddy',
    kind: 'api_key',
    name: 'CB Key',
    note: '',
    is_default: false,
    secret: 'cb-key',
    base_url: null,
    region: 'internal',
    model: null,
  });
});

test('the server login is checked per harness as the fallback', async () => {
  let tested = '';
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/harnesses': () => [200, []],
    'GET /api/accounts': () => [200, [account({is_default: true})]],
    'GET /api/accounts/server': () => [
      200,
      ['claude', 'codex', 'codebuddy', 'zcode'].map((harness) => ({harness, status: 'unknown', detail: '', checked_at: null})),
    ],
    'POST /api/accounts/server/codex/test': () => {
      tested = 'codex';
      return [200, {harness: 'codex', status: 'failed', detail: 'Not logged in', checked_at: '2026-11-09T00:00:00Z'}];
    },
  });
  renderAt('/models');
  const codex = (await screen.findByText('Codex')).closest('[id^="harness-"]') as HTMLElement;
  const claude = screen.getByText('Claude Code').closest('[id^="harness-"]') as HTMLElement;
  expect(within(claude).getByText(/已有默认账号/)).toBeInTheDocument();
  expect(within(codex).getByText(/没有默认账号，未指定账号的 bot 用它/)).toBeInTheDocument();
  expect(within(codex).getByText('未检测')).toBeInTheDocument();
  await userEvent.click(within(codex).getByRole('button', {name: '检测'}));
  expect(await within(codex).findByText('Not logged in')).toBeInTheDocument();
  expect(within(codex).getByText('异常')).toBeInTheDocument();
  expect(tested).toBe('codex');
});

test('antigravity subscription opens Google OAuth link and submits pasted code', async () => {
  let sent: Record<string, unknown> | undefined;
  let pasted: Record<string, unknown> | undefined;
  let list: object[] = [];
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/harnesses': () => [200, []],
    'GET /api/accounts': () => [200, list],
    'POST /api/accounts': (body) => {
      sent = body as Record<string, unknown>;
      const created = account({id: 9, ...sent, masked_secret: null, logged_in: false});
      list = [created];
      return [201, created];
    },
    'POST /api/accounts/9/login': () => [
      200,
      {
        status: 'running',
        url: 'https://accounts.google.com/o/oauth2/auth?state=abc',
        code: null,
        needs_input: true,
        message: '',
      },
    ],
    'POST /api/accounts/9/login/code': (body) => {
      pasted = body as Record<string, unknown>;
      list = [account({id: 9, ...sent, masked_secret: null, logged_in: true})];
      return [200, {status: 'done', url: null, code: null, needs_input: true, message: '登录成功'}];
    },
  });
  renderAt('/models');
  await userEvent.click(await screen.findByRole('button', {name: '添加 Antigravity 账号'}));
  const dialog = screen.getByRole('dialog', {name: '添加账号'});
  expect(within(dialog).getByLabelText('Harness')).toHaveValue('antigravity');
  expect(within(dialog).getByLabelText('类型')).toHaveValue('subscription');
  await userEvent.type(within(dialog).getByLabelText('名称'), '林楚海的 AG');
  await userEvent.click(within(dialog).getByRole('button', {name: '保存'}));

  const login = await screen.findByRole('dialog', {name: '登录 Antigravity：林楚海的 AG'});
  expect(sent).toEqual({
    harness: 'antigravity',
    kind: 'subscription',
    name: '林楚海的 AG',
    note: '',
    is_default: false,
  });
  expect(await within(login).findByRole('link', {name: /accounts\.google\.com/})).toHaveAttribute(
    'href',
    'https://accounts.google.com/o/oauth2/auth?state=abc',
  );
  await userEvent.type(within(login).getByLabelText('授权码或回调链接'), '4/0AcvD-auth-code');
  await userEvent.click(within(login).getByRole('button', {name: '提交授权码'}));
  expect(await within(login).findByText(/登录成功/)).toBeInTheDocument();
  expect(pasted).toEqual({code: '4/0AcvD-auth-code'});
});
