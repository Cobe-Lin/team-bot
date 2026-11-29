import {render, screen} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {afterEach, expect, test, vi} from 'vitest';

import {alice, mockApi, tokenFor} from '../test-utils';
import {AuthProvider} from '../auth';
import {AttachmentList} from '../pages/ChatsPage';

afterEach(() => vi.unstubAllGlobals());

test('file chips offer a reveal-in-folder button that posts per attachment', async () => {
  const calls: number[] = [];
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'POST /api/chats/3/attachments/9/reveal': () => {
      calls.push(9);
      return [200, {ok: true}];
    },
    'POST /api/chats/3/attachments/10/reveal': () => {
      calls.push(10);
      return [200, {ok: false, error: '服务器上没有可用的文件管理器命令'}];
    },
  });
  const alert = vi.spyOn(window, 'alert').mockImplementation(() => {});
  render(
    <AuthProvider>
      <AttachmentList
        chatId={3}
        files={[
          {id: 9, filename: 'demo.txt', size: 12, content_type: 'text/plain'},
          {id: 10, filename: '报告.pdf', size: 1200, content_type: 'application/pdf'},
        ]}
        href={(id) => `/api/chats/3/attachments/${id}`}
      />
    </AuthProvider>,
  );

  await userEvent.click(screen.getByRole('button', {name: '在文件夹中显示 demo.txt'}));
  await vi.waitFor(() => expect(calls).toEqual([9]));

  // A failure from the server is shown, not swallowed.
  await userEvent.click(screen.getByRole('button', {name: '在文件夹中显示 报告.pdf'}));
  await vi.waitFor(() =>
    expect(alert).toHaveBeenCalledWith('打不开所在文件夹：服务器上没有可用的文件管理器命令'),
  );
  expect(calls).toEqual([9, 10]);
});

test('share pages render attachments without reveal controls', () => {
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
  });
  render(
    <AuthProvider>
      <AttachmentList
        files={[{id: 9, filename: 'demo.txt', size: 12, content_type: 'text/plain'}]}
        href={(id) => `/s/x/files/${id}`}
      />
    </AuthProvider>,
  );
  expect(screen.getByText('demo.txt')).toBeInTheDocument();
  expect(screen.queryByRole('button', {name: '在文件夹中显示 demo.txt'})).not.toBeInTheDocument();
});
