import {screen, waitFor} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {afterEach, expect, test, vi} from 'vitest';

import {decodeKey} from '../push';
import {alice, mockApi, renderAt, tokenFor} from '../test-utils';

afterEach(() => {
  vi.unstubAllGlobals();
});

function stubPush() {
  const sub = {
    endpoint: 'https://push.test/1',
    toJSON: () => ({endpoint: 'https://push.test/1', keys: {p256dh: 'pk', auth: 'au'}}),
    unsubscribe: vi.fn(async () => true),
  };
  let current: typeof sub | null = null;
  const pushManager = {
    getSubscription: vi.fn(async () => current),
    subscribe: vi.fn(async () => (current = sub)),
  };
  const reg = {pushManager};
  Object.defineProperty(navigator, 'serviceWorker', {
    configurable: true,
    value: {getRegistration: async () => reg, register: async () => reg, ready: Promise.resolve(reg)},
  });
  vi.stubGlobal('PushManager', function PushManager() {});
  vi.stubGlobal('Notification', {requestPermission: async () => 'granted'});
  return {pushManager, sub};
}

test('decodes base64url VAPID keys', () => {
  expect(Array.from(decodeKey('AQID_w'))).toEqual([1, 2, 3, 255]);
});

test('bell subscribes and unsubscribes this browser', async () => {
  const {pushManager, sub} = stubPush();
  const api = mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/chats': () => [200, []],
    'GET /api/push/key': () => [200, {key: 'AQID'}],
    'POST /api/push/subscribe': () => [200, {}],
    'POST /api/push/unsubscribe': () => [200, {}],
  });
  renderAt('/chats');
  const [bell] = await screen.findAllByRole('button', {name: '开启通知'});
  await waitFor(() => expect(bell).toBeEnabled());
  await userEvent.click(bell);
  await waitFor(() => expect(screen.getAllByRole('button', {name: '关闭通知'})[0]).toHaveAttribute('aria-pressed', 'true'));
  expect(pushManager.subscribe).toHaveBeenCalledOnce();
  const call = api.mock.calls.find(([u]) => u === '/api/push/subscribe');
  expect(JSON.parse(String((call![1] as RequestInit).body))).toEqual({endpoint: 'https://push.test/1', keys: {p256dh: 'pk', auth: 'au'}});

  await userEvent.click(screen.getAllByRole('button', {name: '关闭通知'})[0]);
  await waitFor(() => expect(sub.unsubscribe).toHaveBeenCalled());
  expect(api.mock.calls.some(([u]) => u === '/api/push/unsubscribe')).toBe(true);
});

test('shows a friendly message when login is throttled', async () => {
  mockApi({
    'POST /api/auth/refresh': () => [401, {detail: 'not_authenticated'}],
    'POST /api/auth/login': () => [429, {detail: 'too_many_attempts'}],
  });
  renderAt('/login');
  await userEvent.type(await screen.findByLabelText('邮箱'), 'a@x.com');
  await userEvent.type(screen.getByLabelText('密码'), 'password1');
  await userEvent.click(screen.getByRole('button', {name: '登录'}));
  expect(await screen.findByText('登录失败次数过多，请 15 分钟后再试')).toBeInTheDocument();
});
