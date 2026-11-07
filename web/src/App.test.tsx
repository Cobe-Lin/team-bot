import {screen, waitFor} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {afterEach, expect, test, vi} from 'vitest';

import {alice, mockApi, renderAt, tokenFor} from './test-utils';

afterEach(() => vi.unstubAllGlobals());

const health = () => [200, {status: 'ok', version: '9.9.9'}] as [number, unknown];

test('redirects to login when no session can be restored', async () => {
  mockApi({'POST /api/auth/refresh': () => [401, {detail: 'not_authenticated'}]});
  renderAt('/');
  expect(await screen.findByRole('heading', {name: '登录'})).toBeInTheDocument();
});

test('restores session from refresh cookie and shows home', async () => {
  mockApi({'POST /api/auth/refresh': () => [200, tokenFor(alice)], 'GET /api/health': health});
  renderAt('/status');
  expect(await screen.findByText(/v9\.9\.9/)).toBeInTheDocument();
  expect(screen.getByRole('link', {name: '用户管理'})).toBeInTheDocument();
});

test('login with valid credentials lands on home', async () => {
  const api = mockApi({
    'POST /api/auth/refresh': () => [401, {detail: 'not_authenticated'}],
    'POST /api/auth/login': () => [200, tokenFor(alice)],
    'GET /api/health': health,
  });
  renderAt('/login');
  await userEvent.type(await screen.findByLabelText('邮箱'), 'alice@x.com');
  await userEvent.type(screen.getByLabelText('密码'), 'password1');
  await userEvent.click(screen.getByRole('button', {name: '登录'}));
  expect(await screen.findByRole('heading', {name: '聊天'})).toBeInTheDocument();
  const loginCall = api.mock.calls.find(([url]) => url === '/api/auth/login');
  expect(JSON.parse(String(loginCall![1]!.body))).toEqual({
    email: 'alice@x.com',
    password: 'password1',
  });
});

test('unverified login offers resend', async () => {
  const api = mockApi({
    'POST /api/auth/refresh': () => [401, {detail: 'not_authenticated'}],
    'POST /api/auth/login': () => [403, {detail: 'email_not_verified'}],
    'POST /api/auth/resend-verification': () => [202],
  });
  renderAt('/login');
  await userEvent.type(await screen.findByLabelText('邮箱'), 'bob@x.com');
  await userEvent.type(screen.getByLabelText('密码'), 'password1');
  await userEvent.click(screen.getByRole('button', {name: '登录'}));
  expect(await screen.findByText(/邮箱尚未验证/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', {name: '重新发送'}));
  expect(await screen.findByText(/新的验证邮件已发出/)).toBeInTheDocument();
  expect(api.mock.calls.some(([url]) => url === '/api/auth/resend-verification')).toBe(true);
});

test('wrong password shows a readable error', async () => {
  mockApi({
    'POST /api/auth/refresh': () => [401, {detail: 'not_authenticated'}],
    'POST /api/auth/login': () => [401, {detail: 'invalid_credentials'}],
  });
  renderAt('/login');
  await userEvent.type(await screen.findByLabelText('邮箱'), 'a@x.com');
  await userEvent.type(screen.getByLabelText('密码'), 'nope-nope');
  await userEvent.click(screen.getByRole('button', {name: '登录'}));
  expect(await screen.findByRole('alert')).toHaveTextContent('邮箱或密码错误');
});

test('registration requiring verification shows the check-email screen', async () => {
  mockApi({
    'POST /api/auth/refresh': () => [401, {detail: 'not_authenticated'}],
    'POST /api/auth/register': () => [
      201,
      {user: {...alice, email: 'bob@x.com', is_admin: false}, verification_required: true},
    ],
  });
  renderAt('/register');
  await userEvent.type(await screen.findByLabelText('昵称'), 'Bob');
  await userEvent.type(screen.getByLabelText('邮箱'), 'bob@x.com');
  await userEvent.type(screen.getByLabelText(/密码/), 'password1');
  await userEvent.click(screen.getByRole('button', {name: '注册'}));
  expect(await screen.findByText('bob@x.com')).toBeInTheDocument();
  expect(screen.getByRole('heading', {name: '请验证邮箱'})).toBeInTheDocument();
});

test('registration rejects short password client-side', async () => {
  const api = mockApi({'POST /api/auth/refresh': () => [401, {detail: 'not_authenticated'}]});
  renderAt('/register');
  await userEvent.type(await screen.findByLabelText('昵称'), 'Bob');
  await userEvent.type(screen.getByLabelText('邮箱'), 'bob@x.com');
  await userEvent.type(screen.getByLabelText(/密码/), 'short');
  await userEvent.click(screen.getByRole('button', {name: '注册'}));
  expect(await screen.findByRole('alert')).toHaveTextContent('密码至少 8 位');
  expect(api.mock.calls.some(([url]) => url === '/api/auth/register')).toBe(false);
});

test('verify-email consumes the token once', async () => {
  const api = mockApi({
    'POST /api/auth/refresh': () => [401, {detail: 'not_authenticated'}],
    'POST /api/auth/verify': () => [200, alice],
  });
  renderAt('/verify-email?token=abc');
  expect(await screen.findByText(/验证成功/)).toBeInTheDocument();
  const calls = api.mock.calls.filter(([url]) => url === '/api/auth/verify');
  expect(calls).toHaveLength(1);
  expect(JSON.parse(String(calls[0][1]!.body))).toEqual({token: 'abc'});
});

test('admin can manually verify a pending user', async () => {
  let bobVerified = false;
  const bob = {...alice, id: 2, email: 'bob@x.com', display_name: 'Bob', is_admin: false};
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/admin/users': () => [200, [{...bob, is_verified: bobVerified}, alice]],
    'POST /api/admin/users/2/verify': (_b, init) => {
      expect((init.headers as Record<string, string>).Authorization).toBe('Bearer tok');
      bobVerified = true;
      return [200, {...bob, is_verified: true}];
    },
  });
  renderAt('/admin/users');
  await userEvent.click(await screen.findByRole('button', {name: '通过验证'}));
  expect(await screen.findAllByText('已验证')).toHaveLength(2);
});

test('admin creates and deletes users', async () => {
  const bob = {...alice, id: 2, email: 'bob@x.com', display_name: 'Bob', is_admin: false};
  let users = [alice];
  let posted: Record<string, unknown> = {};
  const api = mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/admin/users': () => [200, users],
    'POST /api/admin/users': (body) => {
      posted = body as Record<string, unknown>;
      users = [bob, alice];
      return [201, bob];
    },
    'DELETE /api/admin/users/2': () => {
      users = [alice];
      return [204, null];
    },
  });
  vi.stubGlobal('confirm', () => true);
  renderAt('/admin/users');
  expect(await screen.findByText('alice@x.com')).toBeInTheDocument();
  expect(screen.queryByRole('button', {name: '删除'})).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', {name: '新建用户'}));
  await userEvent.type(screen.getByLabelText('邮箱'), 'bob@x.com');
  await userEvent.type(screen.getByLabelText('显示名称'), 'Bob');
  await userEvent.type(screen.getByLabelText('初始密码'), 'password1');
  await userEvent.click(screen.getByRole('button', {name: '创建'}));
  expect(await screen.findByText('bob@x.com')).toBeInTheDocument();
  expect(posted).toEqual({email: 'bob@x.com', display_name: 'Bob', password: 'password1', is_admin: false});
  await userEvent.click(screen.getByRole('button', {name: '删除'}));
  await waitFor(() => expect(screen.queryByText('bob@x.com')).not.toBeInTheDocument());
  expect(api.mock.calls.some(([u, i]) => u === '/api/admin/users/2' && i?.method === 'DELETE')).toBe(true);
});

test('non-admin is redirected away from admin pages', async () => {
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor({...alice, is_admin: false})],
    'GET /api/health': health,
  });
  renderAt('/admin/users');
  expect(await screen.findByRole('heading', {name: '聊天'})).toBeInTheDocument();
  expect(screen.queryByText('用户管理')).not.toBeInTheDocument();
});

test('authed requests retry once after refreshing an expired token', async () => {
  let refreshes = 0;
  let listCalls = 0;
  mockApi({
    'POST /api/auth/refresh': () => {
      refreshes += 1;
      return [200, tokenFor(alice)];
    },
    'GET /api/admin/users': () => {
      listCalls += 1;
      return listCalls === 1 ? [401, {detail: 'not_authenticated'}] : [200, [alice]];
    },
  });
  renderAt('/admin/users');
  expect(await screen.findByText('alice@x.com')).toBeInTheDocument();
  expect(refreshes).toBe(2);
});
