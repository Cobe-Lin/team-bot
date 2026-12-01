import {fireEvent, screen, waitFor} from '@testing-library/react';
import {afterEach, beforeEach, expect, test, vi} from 'vitest';

import {alice, mockApi, renderAt, tokenFor} from '../test-utils';
import {namePasted} from './ChatsPage';

class FakeSocket {
  readyState = 1;
  onopen: (() => void) | null = null;
  onmessage: ((e: {data: string}) => void) | null = null;
  onclose: ((e: {code: number}) => void) | null = null;
  send() {}
  close() {}
}

beforeEach(() => {
  vi.stubGlobal('WebSocket', FakeSocket);
  localStorage.clear();
});
afterEach(() => vi.unstubAllGlobals());

const chat = {
  id: 3,
  kind: 'dm',
  title: '数据小王',
  project_id: null,
  project_name: null,
  created_by: 1,
  updated_at: '2026-11-07T00:00:00Z',
  avatar_url: null,
  last_message: '',
  unread: 0,
  busy: false,
};
const detail = {
  ...chat,
  members: [
    {user_id: 1, bot_id: null, name: 'Alice', avatar_url: null, repo_ids: [], env_var_ids: []},
    {user_id: null, bot_id: 7, name: '数据小王', avatar_url: null, repo_ids: [], env_var_ids: []},
  ],
  busy_bot_ids: [],
};

/** Opens the chat and records every attachment upload by file name. */
function openChat(): string[] {
  const uploaded: string[] = [];
  const api = mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/chats': () => [200, [chat]],
    'GET /api/chats/3': () => [200, detail],
    'GET /api/chats/3/messages?limit=50': () => [200, []],
    'POST /api/chats/3/read': () => [200, {}],
  });
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
      if (String(input) === '/api/chats/3/attachments' && init.body instanceof FormData) {
        const file = init.body.get('file') as File;
        uploaded.push(file.name);
        return new Response(JSON.stringify({id: uploaded.length, filename: file.name, size: file.size}), {status: 201});
      }
      return api(input, init);
    }),
  );
  renderAt('/chats/3');
  return uploaded;
}

const clipboard = (files: File[], types: string[]) => ({clipboardData: {files, types, getData: () => ''}});

test('a pasted screenshot becomes an attachment with its own name', async () => {
  const uploaded = openChat();
  const input = await screen.findByRole('textbox', {name: '消息'});
  const shot = new File(['png'], 'image.png', {type: 'image/png'});
  fireEvent.paste(input, clipboard([shot], ['Files']));
  await waitFor(() => expect(uploaded).toHaveLength(1));
  expect(uploaded[0]).toMatch(/^pasted-\d{8}-\d{6}-\w+\.png$/);
  expect(await screen.findByRole('button', {name: `移除 ${uploaded[0]}`})).toBeInTheDocument();
  expect(screen.getByRole('button', {name: '发送'})).toBeEnabled();
});

test('a copied file keeps its name; rich text from Office pastes as text', async () => {
  const uploaded = openChat();
  const input = await screen.findByRole('textbox', {name: '消息'});
  const report = new File(['x'], '周报.xlsx', {type: 'application/vnd.ms-excel'});
  fireEvent.paste(input, clipboard([report], ['Files']));
  await waitFor(() => expect(uploaded).toEqual(['周报.xlsx']));

  const cells = new File(['png'], 'image.png', {type: 'image/png'});
  fireEvent.paste(input, clipboard([cells], ['text/plain', 'text/html', 'Files']));
  await new Promise((r) => setTimeout(r, 20));
  expect(uploaded).toEqual(['周报.xlsx']);
});

test('files dropped on the composer are uploaded', async () => {
  const uploaded = openChat();
  const input = await screen.findByRole('textbox', {name: '消息'});
  const box = input.closest('[data-testid="composer"]') as HTMLElement;
  const a = new File(['a'], 'a.csv', {type: 'text/csv'});
  const b = new File(['b'], 'b.pdf', {type: 'application/pdf'});
  const dataTransfer = {files: [a, b], types: ['Files'], dropEffect: 'none'};
  fireEvent.dragOver(box, {dataTransfer});
  expect(screen.getByText('松开即可添加附件')).toBeInTheDocument();
  fireEvent.drop(box, {dataTransfer});
  await waitFor(() => expect(uploaded).toEqual(['a.csv', 'b.pdf']));
  expect(screen.queryByText('松开即可添加附件')).toBeNull();
});

test('namePasted leaves real file names alone', () => {
  const kept = new File(['x'], 'design.png', {type: 'image/png'});
  expect(namePasted(kept)).toBe(kept);
  expect(namePasted(new File(['x'], 'image.JPEG', {type: 'image/jpeg'})).name).toMatch(/\.jpeg$/);
});
