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

test('loads older search pages via before cursor and renders matched attachment names', async () => {
  const firstPage = Array.from({length: 50}, (_, i) => msg(200 - i, `2027 预测第 ${50 - i} 条`));
  const olderHit = {
    ...msg(10, '成片已发'),
    meta: {attachments: [{id: 9, filename: 'ttunguz-2027-predictions.mp4', size: 123, content_type: 'video/mp4'}]},
  };
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/chats/3/messages/search?q=2027': () => [200, firstPage],
    'GET /api/chats/3/messages/search?q=2027&before=151': () => [200, [olderHit]],
  });
  render(
    <AuthProvider>
      <MessageSearch chatId={3} chatTitle="ai-blog" jump={vi.fn(async () => true)} onClose={() => {}} />
    </AuthProvider>,
  );

  await userEvent.type(await screen.findByLabelText('搜索关键词'), '2027');
  const moreBtn = await screen.findByRole('button', {name: '加载更早的匹配消息'});
  await userEvent.click(moreBtn);
  expect(await screen.findByText(/ttunguz-/)).toBeInTheDocument();
  expect(screen.queryByRole('button', {name: '加载更早的匹配消息'})).not.toBeInTheDocument();
  expect(screen.getByText('共找到 51 条匹配消息')).toBeInTheDocument();
});
