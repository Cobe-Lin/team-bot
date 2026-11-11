import {describe, expect, it} from 'vitest';

import type {ChatMessage} from '../types';
import {contextShare, formatTokens, latestUsage} from './ContextControl';

const msg = (over: Partial<ChatMessage>): ChatMessage => ({kind: 'text', bot_id: 1, meta: {}, ...over}) as ChatMessage;

describe('context meter helpers', () => {
  it('computes share and formats tokens', () => {
    expect(contextShare({context_tokens: 150000, context_window: 200000})).toBe(0.75);
    expect(contextShare({context_tokens: 10})).toBeNull();
    expect(formatTokens(8200)).toBe('8.2k');
    expect(formatTokens(1_000_000)).toBe('1M');
    expect(formatTokens(512)).toBe('512');
  });

  it('reads the newest usage and stops at a new topic', () => {
    const used = msg({meta: {usage: {context_tokens: 5, context_window: 10}}});
    expect(latestUsage([used, msg({bot_id: null})])).toEqual({context_tokens: 5, context_window: 10});
    expect(latestUsage([used, msg({kind: 'system', bot_id: null, meta: {reset: true}})])).toBeNull();
    expect(latestUsage(null)).toBeNull();
  });
});

describe('per-bot usage', () => {
  it('skips another bot and that bot\'s new-topic note', () => {
    const one = msg({bot_id: 1, meta: {usage: {context_tokens: 5, context_window: 10}}});
    const two = msg({bot_id: 2, meta: {usage: {context_tokens: 9, context_window: 10}}});
    const resetTwo = msg({kind: 'system', bot_id: null, meta: {reset: true, bot_id: 2}});
    expect(latestUsage([one, two, resetTwo], 1)).toEqual({context_tokens: 5, context_window: 10});
    expect(latestUsage([one, two, resetTwo], 2)).toBeNull();
    expect(latestUsage([one, two], 2)).toEqual({context_tokens: 9, context_window: 10});
  });
});
