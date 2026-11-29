/**
 * @fileoverview Tests for the admin-only Token Usage Dashboard, command palette,
 * theme switcher, markdown code copy, bot quick-chat and chat filters.
 */
import {fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {afterEach, expect, test, vi} from 'vitest';

import * as clipboard from '../clipboard';
import {Markdown} from '../components/Markdown';
import {alice, mockApi, renderAt, tokenFor} from '../test-utils';
import {setThemeMode} from '../theme';
import type {MemberUsageDetail, UsageSummary} from '../types';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  localStorage.clear();
  document.documentElement.classList.remove('theme-dark', 'theme-light');
});

const SUMMARY: UsageSummary = {
  range: {days: 30, tz: 'Asia/Shanghai', start_at: '2026-10-31T00:00:00Z', end_at: '2026-11-29T09:00:00Z'},
  totals: {
    total_tokens: 1_280_000,
    input_tokens: 960_000,
    output_tokens: 320_000,
    cache_read_tokens: 410_000,
    cache_creation_tokens: 50_000,
    cost_usd: 4.82,
    cost_recorded_turns: 40,
    turns: 45,
    estimated_turns: 5,
    unreported_turns: 0,
    active_users: 2,
    total_users: 3,
    active_bots: 2,
    avg_tokens_per_turn: 28_444,
    avg_duration_ms: 8400,
  },
  previous: {
    total_tokens: 920_000,
    turns: 34,
    cost_usd: 3.1,
    active_users: 2,
  },
  daily: [
    {date: '2026-11-28', input_tokens: 400_000, output_tokens: 120_000, total_tokens: 520_000, cost_usd: 1.9, turns: 18, active_users: 2},
    {date: '2026-11-29', input_tokens: 560_000, output_tokens: 200_000, total_tokens: 760_000, cost_usd: 2.92, turns: 27, active_users: 2},
  ],
  members: [
    {
      user_id: 1,
      display_name: 'Alice',
      email: 'alice@x.com',
      is_admin: true,
      total_tokens: 880_000,
      input_tokens: 660_000,
      output_tokens: 220_000,
      cache_read_tokens: 300_000,
      cost_usd: 3.4,
      turns: 30,
      estimated_turns: 0,
      avg_tokens_per_turn: 29_333,
      share: 0.6875,
      top_bot: '后端工程师',
      top_harness: 'Claude Code',
      last_active_at: '2026-11-29T08:50:00Z',
    },
    {
      user_id: 2,
      display_name: 'Bob',
      email: 'bob@x.com',
      is_admin: false,
      total_tokens: 400_000,
      input_tokens: 300_000,
      output_tokens: 100_000,
      cache_read_tokens: 110_000,
      cost_usd: 1.42,
      turns: 15,
      estimated_turns: 5,
      avg_tokens_per_turn: 26_667,
      share: 0.3125,
      top_bot: '代码审查官',
      top_harness: 'Codex',
      last_active_at: '2026-11-29T07:10:00Z',
    },
    {
      user_id: 3,
      display_name: 'Carol',
      email: 'carol@x.com',
      is_admin: false,
      total_tokens: 0,
      input_tokens: 0,
      output_tokens: 0,
      cache_read_tokens: 0,
      cost_usd: 0,
      turns: 0,
      estimated_turns: 0,
      avg_tokens_per_turn: 0,
      share: 0,
      top_bot: null,
      top_harness: null,
      last_active_at: null,
    },
  ],
  by_harness: [
    {key: 'claude', label: 'Claude Code', total_tokens: 880_000, input_tokens: 660_000, output_tokens: 220_000, cost_usd: 3.4, turns: 30, share: 0.6875},
    {key: 'codex', label: 'Codex', total_tokens: 400_000, input_tokens: 300_000, output_tokens: 100_000, cost_usd: 1.42, turns: 15, share: 0.3125},
  ],
  by_model: [
    {harness: 'claude', harness_label: 'Claude Code', model: 'claude-sonnet-5-5', total_tokens: 880_000, input_tokens: 660_000, output_tokens: 220_000, cost_usd: 3.4, turns: 30, share: 0.6875},
    {harness: 'codex', harness_label: 'Codex', model: 'gpt-5', total_tokens: 400_000, input_tokens: 300_000, output_tokens: 100_000, cost_usd: 1.42, turns: 15, share: 0.3125},
  ],
  by_bot: [
    {bot_id: 11, bot_name: '后端工程师', harness: 'claude', harness_label: 'Claude Code', avatar_url: null, total_tokens: 880_000, input_tokens: 660_000, output_tokens: 220_000, cost_usd: 3.4, turns: 30, avg_context_tokens: 42_000, share: 0.6875},
    {bot_id: 12, bot_name: '代码审查官', harness: 'codex', harness_label: 'Codex', avatar_url: null, total_tokens: 400_000, input_tokens: 300_000, output_tokens: 100_000, cost_usd: 1.42, turns: 15, avg_context_tokens: 18_500, share: 0.3125},
  ],
  by_source: [
    {key: 'group', label: '群聊协作', total_tokens: 900_000, input_tokens: 680_000, output_tokens: 220_000, cost_usd: 3.5, turns: 32, share: 0.7031},
    {key: 'dm', label: '私聊对话', total_tokens: 380_000, input_tokens: 280_000, output_tokens: 100_000, cost_usd: 1.32, turns: 13, share: 0.2969},
  ],
  filters: {
    harnesses: [{value: 'claude', label: 'Claude Code'}, {value: 'codex', label: 'Codex'}],
    sources: [{value: 'group', label: '群聊协作'}, {value: 'dm', label: '私聊对话'}],
  },
};

const BOB_DETAIL: MemberUsageDetail = {
  range: SUMMARY.range,
  member: SUMMARY.members[1],
  daily: SUMMARY.daily,
  by_bot: [SUMMARY.by_bot[1]],
  by_model: [SUMMARY.by_model[1]],
  by_source: [SUMMARY.by_source[0]],
  recent: [
    {
      id: 99,
      created_at: '2026-11-29T07:10:00Z',
      source: 'group',
      source_label: '群聊协作',
      bot_id: 12,
      bot_name: '代码审查官',
      harness: 'codex',
      harness_label: 'Codex',
      model: 'gpt-5',
      input_tokens: 20_000,
      output_tokens: 5_000,
      cache_read_tokens: 8_000,
      total_tokens: 25_000,
      context_tokens: 25_000,
      context_window: 128_000,
      estimated: false,
      cost_usd: 0.09,
      duration_ms: 4200,
      status: 'done',
      project_name: 'checkout-api',
    },
  ],
};

test('admin views token usage dashboard, filters, switches breakdowns and drills into a member', async () => {
  const api = vi.fn(async (url: string) => {
    if (url === '/api/auth/refresh') return new Response(JSON.stringify(tokenFor(alice)), {status: 200});
    if (url === '/api/chats') return new Response(JSON.stringify([]), {status: 200});
    if (url.startsWith('/api/admin/usage/summary')) return new Response(JSON.stringify(SUMMARY), {status: 200});
    if (url.startsWith('/api/admin/usage/members/2')) return new Response(JSON.stringify(BOB_DETAIL), {status: 200});
    return new Response('{}', {status: 200});
  });
  vi.stubGlobal('fetch', api);

  renderAt('/admin/usage');
  expect(await screen.findByRole('heading', {name: '成员用量看板'})).toBeInTheDocument();
  expect(await screen.findByText('1.28M')).toBeInTheDocument();
  expect(screen.getByText('$4.82')).toBeInTheDocument();
  expect(screen.getByText('2 / 3')).toBeInTheDocument();
  expect(screen.getByText('Carol')).toBeInTheDocument();

  // Hide zero-usage members
  await userEvent.click(screen.getByLabelText('隐藏 0 用量'));
  expect(screen.queryByText('Carol')).not.toBeInTheDocument();

  // Switch breakdown tabs
  await userEvent.click(screen.getByRole('tab', {name: '按模型'}));
  expect(screen.getByText('claude-sonnet-5-5')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('tab', {name: '按场景'}));
  expect(screen.getByText('900k')).toBeInTheDocument();

  // Change time range
  await userEvent.click(screen.getByRole('tab', {name: '近 7 天'}));
  await waitFor(() =>
    expect(api.mock.calls.some(([u]) => String(u).includes('/api/admin/usage/summary?days=7'))).toBe(true),
  );

  // Drill down into Bob
  await userEvent.click(screen.getByText('Bob'));
  const dialog = await screen.findByRole('dialog', {name: 'Bob 的 AI 用量明细'});
  expect(within(dialog).getByText('checkout-api')).toBeInTheDocument();
  expect(within(dialog).getByText('25k')).toBeInTheDocument();
});

test('non-admin is redirected away from usage dashboard and does not see the nav link', async () => {
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor({...alice, is_admin: false})],
    'GET /api/chats': () => [200, []],
  });
  renderAt('/admin/usage');
  expect(await screen.findByRole('heading', {name: '聊天'})).toBeInTheDocument();
  expect(screen.queryByRole('link', {name: '用量看板'})).not.toBeInTheDocument();
});

test('command palette opens with Ctrl+K, respects admin visibility and jumps to pages', async () => {
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/chats': () => [200, []],
    'GET /api/bots?scope=usable': () => [200, []],
    'GET /api/projects': () => [200, []],
    'GET /api/admin/usage/summary?days=30&tz=Asia%2FShanghai': () => [200, SUMMARY],
  });
  renderAt('/chats');
  await screen.findByRole('heading', {name: '聊天'});

  fireEvent.keyDown(window, {key: 'k', ctrlKey: true});
  const dialog = await screen.findByRole('dialog', {name: '快捷跳转'});
  const input = within(dialog).getByLabelText('搜索快捷跳转');
  await userEvent.type(input, '用量看板');
  await userEvent.click(within(dialog).getByRole('button', {name: /用量看板/}));
  await waitFor(() => expect(screen.queryByRole('dialog', {name: '快捷跳转'})).not.toBeInTheDocument());
});

test('theme toggle cycles system -> light -> dark -> system', async () => {
  setThemeMode('system');
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/chats': () => [200, []],
  });
  renderAt('/chats');
  const toggle = await screen.findByRole('button', {name: /切换外观（当前：跟随系统）/});
  await userEvent.click(toggle);
  expect(document.documentElement.classList.contains('theme-light')).toBe(true);
  await userEvent.click(screen.getByRole('button', {name: /切换外观（当前：浅色外观）/}));
  expect(document.documentElement.classList.contains('theme-dark')).toBe(true);
  await userEvent.click(screen.getByRole('button', {name: /切换外观（当前：深色外观）/}));
  expect(document.documentElement.classList.contains('theme-dark')).toBe(false);
  expect(document.documentElement.classList.contains('theme-light')).toBe(false);
});

test('markdown code block displays language and copies code text', async () => {
  const spy = vi.spyOn(clipboard, 'copyText').mockResolvedValue(true);

  render(<Markdown>{'```python\nprint("hi")\n```'}</Markdown>);
  expect(screen.getByText('python')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', {name: '复制代码'}));
  await waitFor(() => expect(spy).toHaveBeenCalledWith('print("hi")'));
  expect(await screen.findByText('已复制')).toBeInTheDocument();
});

test('bot market cards offer a direct chat button for usable bots', async () => {
  const api = mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/chats': () => [200, []],
    'GET /api/bots?scope=market': () => [
      200,
      [
        {
          id: 11,
          owner_id: 1,
          owner_name: 'Alice',
          name: '后端工程师',
          description: 'Python / Go 研发',
          harness: 'claude',
          model: 'claude-sonnet-5-5',
          effort: null,
          visibility: 'public',
          allow_reference: true,
          allow_edit: false,
          forked_from_id: null,
          system_kind: null,
          is_owner: true,
          can_edit: true,
          can_use: true,
          avatar_url: '/api/bots/11/avatar?v=0',
          extensions: [],
          danger_config: {},
          env_var_ids: [],
          has_api_key: false,
          account_id: null,
          email: null,
          smtp: null,
          created_at: '',
          updated_at: '',
        },
      ],
    ],
    'POST /api/chats': () => [
      201,
      {
        id: 42,
        kind: 'dm',
        title: '后端工程师',
        project_id: null,
        project_name: null,
        created_by: 1,
        updated_at: '2026-11-29T08:00:00Z',
        avatar_url: null,
        last_message: '',
        unread: 0,
        members: [],
        busy_bot_ids: [],
      },
    ],
    'GET /api/chats/42': () => [
      200,
      {
        id: 42,
        kind: 'dm',
        title: '后端工程师',
        project_id: null,
        project_name: null,
        created_by: 1,
        updated_at: '2026-11-29T08:00:00Z',
        avatar_url: null,
        last_message: '',
        unread: 0,
        members: [],
        busy_bot_ids: [],
      },
    ],
    'GET /api/chats/42/messages?limit=50': () => [200, []],
    'POST /api/chats/42/read': () => [204],
  });

  renderAt('/bots');
  const btn = await screen.findByRole('button', {name: '去对话'});
  await userEvent.click(btn);
  await waitFor(() =>
    expect(api.mock.calls.some(([u, i]) => u === '/api/chats' && (i as RequestInit)?.method === 'POST')).toBe(true),
  );
});

test('chat list filter tabs narrow conversations to unread, groups and DMs', async () => {
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/chats': () => [
      200,
      [
        {id: 1, kind: 'group', title: '研发群', project_id: 1, project_name: 'api', created_by: 1, updated_at: '2026-11-29T08:00:00Z', avatar_url: null, last_message: 'hi', unread: 2},
        {id: 2, kind: 'dm', title: '后端工程师', project_id: null, project_name: null, created_by: 1, updated_at: '2026-11-29T07:00:00Z', avatar_url: null, last_message: 'done', unread: 0},
      ],
    ],
  });
  renderAt('/chats');
  expect(await screen.findByText('研发群')).toBeInTheDocument();
  expect(screen.getByText('后端工程师')).toBeInTheDocument();

  await userEvent.click(screen.getByRole('tab', {name: /未读/}));
  expect(screen.getByText('研发群')).toBeInTheDocument();
  expect(screen.queryByText('后端工程师')).not.toBeInTheDocument();

  await userEvent.click(screen.getByRole('tab', {name: '私聊'}));
  expect(screen.queryByText('研发群')).not.toBeInTheDocument();
  expect(screen.getByText('后端工程师')).toBeInTheDocument();
});
