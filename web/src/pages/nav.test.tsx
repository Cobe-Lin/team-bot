import {fireEvent, screen, waitFor} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {afterEach, expect, test, vi} from 'vitest';

import {alice, mockApi, renderAt, tokenFor} from '../test-utils';

afterEach(() => vi.unstubAllGlobals());

const specRoutes = {
  'POST /api/auth/refresh': () => [200, tokenFor(alice)] as [number, unknown],
  'GET /api/specs?scope=market': () => [200, []] as [number, unknown],
  'GET /api/specs/categories': () => [200, ['编程']] as [number, unknown],
};

async function openEditor() {
  renderAt('/specs');
  await userEvent.click(await screen.findByRole('button', {name: '新建规范'}));
  return screen.getByRole('dialog', {name: '新建规范'});
}

test('backdrop click keeps an edited modal open', async () => {
  mockApi(specRoutes);
  const dialog = await openEditor();
  await userEvent.type(screen.getByLabelText('正文（Markdown）'), '草稿');
  fireEvent.mouseDown(dialog);
  fireEvent.click(dialog);
  expect(screen.getByRole('dialog', {name: '新建规范'})).toBeInTheDocument();
  expect(screen.getByLabelText('正文（Markdown）')).toHaveValue('草稿');
});

test('selecting text and releasing on the backdrop does not close', async () => {
  mockApi(specRoutes);
  const dialog = await openEditor();
  fireEvent.mouseDown(screen.getByLabelText('标题'));
  fireEvent.click(dialog);
  expect(screen.getByRole('dialog', {name: '新建规范'})).toBeInTheDocument();
});

test('a clean modal still closes on the backdrop', async () => {
  mockApi(specRoutes);
  const dialog = await openEditor();
  fireEvent.mouseDown(dialog);
  fireEvent.click(dialog);
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
});

test('closing an edited modal asks first', async () => {
  mockApi(specRoutes);
  await openEditor();
  await userEvent.type(screen.getByLabelText('标题'), 'x');
  const ask = vi.fn(() => false);
  window.confirm = ask;
  await userEvent.click(screen.getByRole('button', {name: '关闭'}));
  expect(ask).toHaveBeenCalledWith('放弃未保存的修改？');
  expect(screen.getByRole('dialog', {name: '新建规范'})).toBeInTheDocument();
  window.confirm = () => true;
  await userEvent.click(screen.getByRole('button', {name: '关闭'}));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
});

test('the bots tab lives in the URL', async () => {
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/bots?scope=mine': () => [200, []],
  });
  renderAt('/bots?scope=mine');
  expect(await screen.findByText('还没有 Bot')).toBeInTheDocument();
});

test('signing in returns to the full original URL', async () => {
  mockApi({
    'POST /api/auth/refresh': () => [401, {detail: 'no_session'}],
    'POST /api/auth/login': () => [200, tokenFor(alice)],
    'GET /api/bots?scope=mine': () => [200, []],
  });
  renderAt('/bots?scope=mine');
  await userEvent.type(await screen.findByLabelText('邮箱'), 'alice@x.com');
  await userEvent.type(screen.getByLabelText('密码'), 'password123');
  await userEvent.click(screen.getByRole('button', {name: '登录'}));
  expect(await screen.findByText('还没有 Bot')).toBeInTheDocument();
});
