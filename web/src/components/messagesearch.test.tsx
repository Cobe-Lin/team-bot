import {render, screen, waitFor} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {afterEach, expect, test, vi} from 'vitest';

import {alice, mockApi, tokenFor} from '../test-utils';
import {AuthProvider} from '../auth';
import {MessageSearch} from './MessageSearch';

afterEach(() => vi.unstubAllGlobals());

const msg = (id: number, content: string) => ({
  id,
  chat_id: 3,
  user_id: 1,
  bot_id: null,
  sender_name: 'Alice',
  kind: 'text',
  content,
  meta: {},
  status: 'done',
  created_at: '2026-11-14T09:00:00Z',
});

function renderSearch(jump: (id: number) => Promise<boolean>, onClose = () => {}) {
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/chats/3/messages/search?q=%E5%91%A8%E6%8A%A5': () => [
      200,
      [msg(11, '上周的周报还没写'), msg(5, '周报已发出')],
    ],
  });
  render(
    <AuthProvider>
      <MessageSearch chatId={3} chatTitle="数据小王" jump={jump} onClose={onClose} />
    </AuthProvider>,
  );
}

test('searches on typing and highlights the keyword', async () => {
  renderSearch(vi.fn(async () => true));
  await userEvent.type(await screen.findByLabelText('搜索关键词'), '周报');
  expect(await screen.findByRole('list', {name: '搜索结果'})).toBeInTheDocument();
  const marks = await screen.findAllByText('周报');
  expect(marks.length).toBeGreaterThanOrEqual(2);
  // The row's accessible name joins the snippet parts around the highlight.
  expect(screen.getByRole('button', {name: /周报已发出/})).toBeInTheDocument();
});

test('clicking a result jumps and closes; a failed jump stays open with a hint', async () => {
  const jump = vi.fn(async () => true);
  const onClose = vi.fn();
  renderSearch(jump, onClose);
  await userEvent.type(await screen.findByLabelText('搜索关键词'), '周报');
  await userEvent.click(await screen.findByRole('button', {name: /周报已发出/}));
  await waitFor(() => expect(jump).toHaveBeenCalledWith(5));
  await waitFor(() => expect(onClose).toHaveBeenCalled());
});

test('a jump that cannot load the message explains instead of closing', async () => {
  renderSearch(vi.fn(async () => false));
  await userEvent.type(await screen.findByLabelText('搜索关键词'), '周报');
  await userEvent.click(await screen.findByRole('button', {name: /周报已发出/}));
  expect(await screen.findByText(/那条消息加载不出来了/)).toBeInTheDocument();
});
