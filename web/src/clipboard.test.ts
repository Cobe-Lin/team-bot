import {afterEach, expect, test, vi} from 'vitest';

import {copyText} from './clipboard';

function secure(value: boolean) {
  Object.defineProperty(window, 'isSecureContext', {value, configurable: true});
}

afterEach(() => vi.restoreAllMocks());

test('falls back to execCommand when the Clipboard API is missing (plain HTTP)', async () => {
  secure(false);
  const exec = vi.fn(() => true);
  document.execCommand = exec;
  expect(await copyText('http://host/s/abc')).toBe(true);
  expect(exec).toHaveBeenCalledWith('copy');
  expect(document.querySelector('textarea')).toBeNull();
});

test('uses the Clipboard API in a secure context', async () => {
  secure(true);
  const writeText = vi.fn(() => Promise.resolve());
  Object.defineProperty(navigator, 'clipboard', {value: {writeText}, configurable: true});
  expect(await copyText('x')).toBe(true);
  expect(writeText).toHaveBeenCalledWith('x');
});
