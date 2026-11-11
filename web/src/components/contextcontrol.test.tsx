import {render, screen} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {expect, test, vi} from 'vitest';

import type {ChatMessage} from '../types';
import {ContextControl} from './ContextControl';

const authed = vi.fn().mockResolvedValue(undefined);
vi.mock('../auth', () => ({useAuth: () => ({authed})}));

const usage = (bot_id: number, context_tokens: number) =>
  ({id: bot_id, kind: 'text', bot_id, meta: {usage: {context_tokens, context_window: 100}}}) as unknown as ChatMessage;

test('compacts one bot of a group', async () => {
  const bots = [
    {id: 1, name: 'Alpha'},
    {id: 2, name: 'Beta'},
  ];
  render(<ContextControl chatId={7} messages={[usage(1, 20), usage(2, 90)]} busy={false} busyBotIds={[]} bots={bots} />);
  await userEvent.click(screen.getByRole('button', {name: '管理上下文'}));
  await userEvent.selectOptions(screen.getByLabelText(/对哪个 bot/), '2');
  expect(screen.getByTestId('context-share')).toHaveTextContent('Beta 上下文已用 90%');
  await userEvent.click(screen.getByRole('button', {name: '压缩上下文'}));
  expect(authed).toHaveBeenCalledWith('/api/chats/7/compact', {body: {bot_id: 2}});
});

test('a busy target cannot be compacted', async () => {
  render(<ContextControl chatId={7} busy busyBotIds={[1]} bots={[{id: 1, name: 'Alpha'}]} />);
  await userEvent.click(screen.getByRole('button', {name: '管理上下文'}));
  expect(screen.getByRole('button', {name: '压缩上下文'})).toBeDisabled();
});
