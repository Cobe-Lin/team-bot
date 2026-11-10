/**
 * @fileoverview Unsent composer drafts, one per user and chat, so leaving a
 * chat half-way through a message does not lose it.
 *
 * Kept in localStorage so drafts also survive a reload; an in-memory copy
 * keeps them for the session when storage is blocked.
 */

/** Text and already-uploaded attachments not yet sent. */
export interface Draft {
  text: string;
  files: {id: number; filename: string}[];
}

const memory = new Map<string, Draft>();

function key(userId: number | undefined, chatId: number): string {
  return `team-bot:draft:${userId ?? 0}:${chatId}`;
}

/** The saved draft for a chat, or an empty one. */
export function loadDraft(userId: number | undefined, chatId: number): Draft {
  const k = key(userId, chatId);
  try {
    const raw = localStorage.getItem(k);
    if (raw) {
      const d = JSON.parse(raw) as Partial<Draft>;
      return {text: typeof d.text === 'string' ? d.text : '', files: Array.isArray(d.files) ? d.files : []};
    }
  } catch {
    // Storage blocked or corrupt: fall back to this session's copy.
  }
  return memory.get(k) ?? {text: '', files: []};
}

/** Saves a chat's draft; an empty draft removes it. */
export function saveDraft(userId: number | undefined, chatId: number, draft: Draft): void {
  const k = key(userId, chatId);
  const empty = !draft.text && draft.files.length === 0;
  if (empty) memory.delete(k);
  else memory.set(k, draft);
  try {
    if (empty) localStorage.removeItem(k);
    else localStorage.setItem(k, JSON.stringify(draft));
  } catch {
    // Quota or privacy mode: the in-memory copy still covers this session.
  }
}
