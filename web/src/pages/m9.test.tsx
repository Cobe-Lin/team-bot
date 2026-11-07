import {screen, waitFor, within} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {expect, test} from 'vitest';

import {alice, mockApi, renderAt, tokenFor} from '../test-utils';

const schedule = {
  id: 4,
  bot_id: 7,
  bot_name: 'Coder',
  chat_id: 3,
  chat_kind: 'dm',
  chat_title: 'Coder',
  project_id: null,
  description: '工作日早上汇报',
  cron: '0 9 * * 1-5',
  timezone: 'Asia/Shanghai',
  instruction: '汇报进度',
  enabled: true,
  last_run_at: null,
  last_status: null,
  next_run_at: '2026-11-09T01:00:00Z',
  created_at: '2026-11-07T00:00:00Z',
};

const bot = {id: 7, name: 'Coder'};
const group = {id: 9, kind: 'group', title: '网店开发', project_id: 5};

function bodyOf(api: ReturnType<typeof mockApi>, url: string, method = 'POST') {
  const call = api.mock.calls.find(([u, i]) => u === url && ((i as RequestInit | undefined)?.method ?? 'GET') === method);
  return call ? JSON.parse(String((call[1] as RequestInit).body)) : undefined;
}

test('creates a schedule from a parsed description', async () => {
  let list: unknown[] = [];
  const api = mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/schedules': () => [200, list],
    'GET /api/bots?scope=usable': () => [200, [bot]],
    'GET /api/chats': () => [200, [group]],
    'POST /api/schedules/parse': () => [
      200,
      {cron: '0 9 * * 1-5', timezone: 'Asia/Shanghai', instruction: '汇报进度', next_run_at: '2026-11-09T01:00:00Z'},
    ],
    'POST /api/schedules': () => {
      list = [schedule];
      return [201, schedule];
    },
  });
  renderAt('/schedules');
  expect(await screen.findByText('还没有定时任务')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', {name: /新建任务/}));
  const dialog = await screen.findByRole('dialog');
  await userEvent.selectOptions(await within(dialog).findByLabelText('Bot'), '7');
  await within(dialog).findByRole('option', {name: '群聊：网店开发'});
  await userEvent.selectOptions(within(dialog).getByLabelText('结果发到'), '9');
  await userEvent.type(within(dialog).getByLabelText('描述'), '工作日早上汇报');
  await userEvent.click(within(dialog).getByRole('button', {name: /解析/}));
  await waitFor(() => expect(within(dialog).getByLabelText('Cron')).toHaveValue('0 9 * * 1-5'));
  expect(within(dialog).getByLabelText('指令')).toHaveValue('汇报进度');
  await userEvent.clear(within(dialog).getByLabelText('Cron'));
  await userEvent.type(within(dialog).getByLabelText('Cron'), '30 9 * * 1-5');
  await userEvent.click(within(dialog).getByRole('button', {name: '保存'}));

  await waitFor(() =>
    expect(bodyOf(api, '/api/schedules')).toEqual({
      bot_id: 7,
      chat_id: 9,
      description: '工作日早上汇报',
      cron: '30 9 * * 1-5',
      timezone: 'Asia/Shanghai',
      instruction: '汇报进度',
      enabled: true,
    }),
  );
  expect(await screen.findByText('0 9 * * 1-5 · Asia/Shanghai')).toBeInTheDocument();
});

test('toggles, runs and deletes schedules', async () => {
  let list: Record<string, unknown>[] = [schedule];
  const api = mockApi({
    'POST /api/auth/refresh': () => [200, tokenFor(alice)],
    'GET /api/schedules': () => [200, list],
    'PATCH /api/schedules/4': () => {
      list = [{...schedule, enabled: false, next_run_at: null}];
      return [200, list[0]];
    },
    'POST /api/schedules/4/run': () => [200, {...schedule, last_status: 'Bot 已不在目标会话中'}],
    'DELETE /api/schedules/4': () => {
      list = [];
      return [200];
    },
  });
  window.confirm = () => true;
  renderAt('/schedules');
  await userEvent.click(await screen.findByRole('checkbox', {name: '启用 工作日早上汇报'}));
  expect(await screen.findByText('已暂停')).toBeInTheDocument();
  expect(bodyOf(api, '/api/schedules/4', 'PATCH')).toEqual({enabled: false});
  await userEvent.click(screen.getByRole('button', {name: '立即运行 工作日早上汇报'}));
  await waitFor(() => expect(api.mock.calls.some(([u]) => u === '/api/schedules/4/run')).toBe(true));
  await userEvent.click(screen.getByRole('button', {name: '删除 工作日早上汇报'}));
  expect(await screen.findByText('还没有定时任务')).toBeInTheDocument();
});
