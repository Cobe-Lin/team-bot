import {render, screen} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {afterEach, expect, test, vi} from 'vitest';

import {DownloadButton} from './DownloadButton';

afterEach(() => vi.unstubAllGlobals());

test('download shows progress, then confirms the save', async () => {
  let release!: () => void;
  const gate = new Promise<void>((r) => (release = r));
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      await gate;
      return new Response('hello', {headers: {'content-type': 'text/plain', 'content-length': '5'}});
    }),
  );
  URL.createObjectURL = vi.fn(() => 'blob:x');
  URL.revokeObjectURL = vi.fn();
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});

  render(<DownloadButton href="/f?download=1" filename="报告.txt" />);
  await userEvent.click(screen.getByRole('button', {name: '下载 报告.txt'}));
  expect(await screen.findByRole('status')).toHaveTextContent('正在下载');
  release();
  expect(await screen.findByText(/已下载/)).toBeInTheDocument();
  expect(click).toHaveBeenCalledOnce();
});

test('a failed download says so', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response('', {status: 404})));
  render(<DownloadButton href="/f" filename="a.txt" />);
  await userEvent.click(screen.getByRole('button', {name: '下载 a.txt'}));
  expect(await screen.findByRole('status')).toHaveTextContent('下载失败');
});
