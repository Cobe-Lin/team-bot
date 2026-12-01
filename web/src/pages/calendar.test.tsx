import {screen, waitFor, within} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {afterEach, beforeEach, expect, test, vi} from 'vitest';

import {alice, mockApi, renderAt, tokenFor} from '../test-utils';
import type {Meeting} from '../types';

beforeEach(() => vi.spyOn(window, 'confirm').mockReturnValue(true));
afterEach(() => vi.unstubAllGlobals());

/** Monday of this week at 10:00 local, so events land on the current week. */
function monday(hour: number): string {
  const now = new Date();
  const shift = (now.getDay() + 6) % 7;
  const d = new Date(now.getFullYear(), now.getMonth(), now.getDate() - shift, hour, 0, 0, 0);
  return d.toISOString();
}

/** Today at `hour` local — the busy view only shows the anchor day. */
function todayAt(hour: number): string {
  const now = new Date();
  return new Date(now.getFullYear(), now.getMonth(), now.getDate(), hour, 0, 0, 0).toISOString();
}

const meeting = (id: number, over: Partial<Meeting>): Meeting => ({
  id,
  bot_id: 5,
  bot_name: '会议小助手',
  owner_id: 1,
  owner_name: 'Alice',
  can_manage: true,
  chat_id: 3,
  chat_kind: 'dm',
  chat_title: '',
  platform: 'feishu',
  platform_label: '飞书',
  invite_url: 'https://vc.feishu.cn/j/123456789',
  meeting_no: '123456789',
  note: '',
  topic: '',
  status: 'pending',
  starts_at: monday(10),
  ends_at: monday(11),
  started_at: null,
  ended_at: null,
  minute_token: '',
  attempts: 0,
  last_error: '',
  minutes_attachment_id: null,
  registered_at: monday(9),
  ...over,
});

test('the week calendar shows meetings in their slots with status and platform', async () => {
  const overlap = meeting(2, {topic: '重叠的会', starts_at: monday(10), ends_at: monday(12)});
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/meetings': () => [
      200,
      [
        meeting(1, {topic: '项目周会'}),
        overlap,
        meeting(3, {status: 'done', starts_at: monday(14), ends_at: monday(15)}),
        meeting(4, {
          platform: 'zoom',
          platform_label: 'Zoom',
          status: 'unsupported',
          starts_at: monday(16),
          ends_at: monday(17),
        }),
      ],
    ],
  });
  renderAt('/calendar');

  // Events render as labelled buttons; the done one is marked with a check.
  expect(await screen.findByRole('button', {name: /项目周会 飞书 10:00 – 11:00/})).toBeInTheDocument();
  expect(screen.getByRole('button', {name: /重叠的会 飞书 10:00 – 12:00/})).toBeInTheDocument();
  expect(screen.getByRole('button', {name: /123456789 飞书 14:00 – 15:00/})).toBeInTheDocument();
  expect(screen.getByText('✓ 123456789')).toBeInTheDocument();
  expect(screen.getByRole('button', {name: /123456789 Zoom 16:00 – 17:00/})).toBeInTheDocument();
  // Overlapping meetings sit side by side rather than covering each other up.
  const first = screen.getByRole('button', {name: /项目周会/}).style;
  expect(first.width).toBe('calc(50% - 4px)');
});

test('clicking a meeting opens details with owner actions', async () => {
  const calls: Record<string, number> = {};
  let current = meeting(1, {topic: '项目周会', note: '留意排期'});
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/meetings': () => [200, [current]],
    'PATCH /api/meetings/1': (body) => {
      calls.patch = (calls.patch ?? 0) + 1;
      current = {...current, ...(body as object)};
      return [200, current];
    },
    'POST /api/meetings/1/check': () => {
      calls.check = (calls.check ?? 0) + 1;
      return [200, current];
    },
  });
  renderAt('/calendar');

  await userEvent.click(await screen.findByRole('button', {name: /项目周会/}));
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).getByText('项目周会')).toBeInTheDocument();
  expect(within(dialog).getByText('等待会议结束')).toBeInTheDocument();
  expect(within(dialog).getByText('留意排期')).toBeInTheDocument();

  await userEvent.click(within(dialog).getByRole('button', {name: '立即检查'}));
  await waitFor(() => expect(calls.check).toBe(1));

  await userEvent.click(within(dialog).getByRole('button', {name: '取消登记'}));
  await waitFor(() => expect(calls.patch).toBe(1));
});

test('the month view shows chips and drills into a week on day click', async () => {
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/meetings': () => [200, [meeting(1, {topic: '项目周会'})]],
  });
  renderAt('/calendar');
  await userEvent.click(await screen.findByRole('button', {name: '月'}));

  // Chips carry the same labels as the week blocks; clicking one opens details.
  const chip = await screen.findByRole('button', {name: /项目周会 飞书 10:00 – 11:00/});
  expect(within(chip).getByText(/10:00 项目周会/)).toBeInTheDocument();
  await userEvent.click(chip);
  expect(await screen.findByRole('dialog')).toBeInTheDocument();

  // Clicking a day number drills into that day's time grid.
  await userEvent.click(screen.getByRole('button', {name: '关闭'}));
  const now = new Date();
  await userEvent.click(
    screen.getByRole('button', {name: `查看 ${now.getMonth() + 1}月${now.getDate()}日 那一天`}),
  );
  expect(await screen.findByText('08:00')).toBeInTheDocument();
});

test('empty weeks show a hint pointing to chat registration', async () => {
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/meetings': () => [200, []],
  });
  renderAt('/calendar');
  expect(await screen.findByText('今天')).toBeInTheDocument();
  // The subtitle explains how meetings get onto the calendar.
  expect(screen.getByText(/发给 bot 一个会议链接即可登记/)).toBeInTheDocument();
});

test('the bot-calendar rail filters by checkbox and search', async () => {
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/meetings': () => [
      200,
      [
        meeting(1, {topic: '项目周会', bot_id: 5, bot_name: '小王'}),
        meeting(2, {
          topic: '代码评审',
          bot_id: 6,
          bot_name: '小李',
          starts_at: monday(13),
          ends_at: monday(14),
        }),
      ],
    ],
  });
  renderAt('/calendar');
  expect(await screen.findByRole('button', {name: /项目周会/})).toBeInTheDocument();
  expect(screen.getByRole('checkbox', {name: '小王'})).toBeChecked();
  expect(screen.getByRole('checkbox', {name: '小李'})).toBeChecked();

  // Unchecking a bot removes only their events from the grid.
  await userEvent.click(screen.getByRole('checkbox', {name: '小李'}));
  expect(screen.queryByRole('button', {name: /代码评审/})).not.toBeInTheDocument();
  expect(screen.getByRole('button', {name: /项目周会/})).toBeInTheDocument();

  // The search box narrows the rail itself.
  await userEvent.type(screen.getByLabelText('搜索 Bot'), '小王');
  expect(screen.getByRole('checkbox', {name: '小王'})).toBeInTheDocument();
  expect(screen.queryByRole('checkbox', {name: '小李'})).not.toBeInTheDocument();
});

test('the mini month highlights today and jumps to a day', async () => {
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/meetings': () => [200, []],
  });
  renderAt('/calendar');
  const now = new Date();
  expect(await screen.findByRole('button', {name: `跳到 ${now.getMonth() + 1}月${now.getDate()}日`}))
    .toBeInTheDocument();
  // Picking a day from the rail anchors the main grid on that week.
  await userEvent.click(
    screen.getByRole('button', {name: `跳到 ${now.getMonth() + 1}月${now.getDate()}日`}),
  );
  expect(screen.getByText('今天')).toBeInTheDocument();
});

test('the day view shows one wide column and opens details', async () => {
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/meetings': () => [
      200,
      [meeting(1, {topic: '项目周会', starts_at: todayAt(10), ends_at: todayAt(11)})],
    ],
  });
  renderAt('/calendar');
  await userEvent.click(await screen.findByRole('button', {name: '日'}));

  expect(await screen.findByText('08:00')).toBeInTheDocument();
  const block = await screen.findByRole('button', {name: /项目周会 飞书 10:00 – 11:00/});
  expect(block).toBeInTheDocument();
  await userEvent.click(block);
  expect(await screen.findByRole('dialog')).toBeInTheDocument();
});

test('bot filter reset button restores hidden calendars and month overflow opens day view', async () => {
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/meetings': () => [
      200,
      [
        meeting(1, {topic: '早会', bot_id: 5, bot_name: '小王', starts_at: monday(9), ends_at: monday(10)}),
        meeting(2, {topic: '需求评审', bot_id: 6, bot_name: '小李', starts_at: monday(10), ends_at: monday(11)}),
        meeting(3, {topic: '技术方案', bot_id: 6, bot_name: '小李', starts_at: monday(13), ends_at: monday(14)}),
        meeting(4, {topic: '复盘会', bot_id: 6, bot_name: '小李', starts_at: monday(15), ends_at: monday(16)}),
      ],
    ],
  });
  renderAt('/calendar');
  expect(await screen.findByRole('button', {name: /早会/})).toBeInTheDocument();

  // Hide one bot, then restore all via 全部显示.
  await userEvent.click(screen.getByRole('checkbox', {name: '小王'}));
  expect(screen.queryByRole('button', {name: /早会/})).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', {name: '全部显示'}));
  expect(await screen.findByRole('button', {name: /早会/})).toBeInTheDocument();

  // In month view, 4 meetings on Monday collapse into "+ 还有 1 个…", clicking it drills into day view.
  await userEvent.click(screen.getByRole('button', {name: '月'}));
  const more = await screen.findByRole('button', {name: '还有 1 个…'});
  await userEvent.click(more);
  expect(await screen.findByText('08:00')).toBeInTheDocument();
  expect(screen.getByRole('button', {name: /复盘会/})).toBeInTheDocument();
});

test('calendar falls back to topic in note and supports inline topic editing', async () => {
  const row = meeting(9, {
    topic: '',
    meeting_no: '364755292',
    note: '日程主题：对下 support api 的需求。重点关注接口口径',
    starts_at: monday(10),
    ends_at: monday(11),
  });
  let current = row;
  mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/meetings': () => [200, [current]],
    'PATCH /api/meetings/9': (body) => {
      current = {...current, topic: (body as {topic: string}).topic};
      return [200, current];
    },
  });
  renderAt('/calendar');

  // Displays the extracted topic instead of the bare meeting number.
  const block = await screen.findByRole('button', {name: /对下 support api 的需求/});
  await userEvent.click(block);
  const dialog = await screen.findByRole('dialog');
  await userEvent.click(within(dialog).getByRole('button', {name: '编辑会议主题'}));
  const input = within(dialog).getByLabelText('会议主题');
  await userEvent.clear(input);
  await userEvent.type(input, 'Support API 需求评审');
  await userEvent.click(within(dialog).getByRole('button', {name: '保存'}));

  expect(await screen.findByRole('heading', {name: 'Support API 需求评审'})).toBeInTheDocument();
});
