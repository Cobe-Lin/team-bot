import {Editor} from '@tiptap/react';
import StarterKit from '@tiptap/starter-kit';
import {expect, test} from 'vitest';

import {docToMarkdown, markdownToEditorHtml} from './composerMarkdown';

function roundTrip(md: string): string {
  const editor = new Editor({
    extensions: [StarterKit.configure({heading: {levels: [1, 2, 3]}})],
    content: markdownToEditorHtml(md),
  });
  const out = docToMarkdown(editor.state.doc);
  editor.destroy();
  return out;
}

test('round-trips lists, quotes, headings, code blocks and inline formatting', () => {
  expect(roundTrip('')).toBe('');
  expect(roundTrip('你好世界')).toBe('你好世界');
  expect(roundTrip('- 第一项\n- 第二项')).toBe('- 第一项\n- 第二项');
  expect(roundTrip('1. 步骤一\n2. 步骤二')).toBe('1. 步骤一\n2. 步骤二');
  expect(roundTrip('> 引用说明')).toBe('> 引用说明');
  expect(roundTrip('## 小标题\n正文内容')).toBe('## 小标题\n正文内容');
  expect(roundTrip('请检查**生产环境**的`pool_size`配置')).toBe('请检查**生产环境**的`pool_size`配置');
  expect(roundTrip('查看 [接口文档](https://docs.example.com/api) 和 *斜体* 与 ~~删除~~')).toBe(
    '查看 [接口文档](https://docs.example.com/api) 和 *斜体* 与 ~~删除~~',
  );
  expect(roundTrip('```ts\nconst pool_size = 16;\n```')).toBe('```ts\nconst pool_size = 16;\n```');
});

test('preserves multi-line paragraphs and separates lists from trailing paragraphs', () => {
  expect(roundTrip('第一行\n第二行')).toBe('第一行\n第二行');
  expect(roundTrip('请排查：\n- 内存泄漏\n- 连接池\n\n谢谢')).toBe('请排查：\n- 内存泄漏\n- 连接池\n\n谢谢');
  expect(roundTrip('- 外层\n  - 内层')).toBe('- 外层\n  - 内层');
});

test('does not escape identifiers with underscores or @mentions', () => {
  expect(roundTrip('@backend_bot 检查 max_pool_size 和 API_KEY_1')).toBe('@backend_bot 检查 max_pool_size 和 API_KEY_1');
});

test('escapes raw HTML tags safely when restoring drafts', () => {
  const html = markdownToEditorHtml('检查 <script>alert(1)</script> 和 [bad](javascript:alert(1))');
  expect(html).not.toContain('<script>');
  expect(html).not.toContain('<a');
  expect(roundTrip('检查 <div>标签</div>')).toBe('检查 <div>标签</div>');
});
