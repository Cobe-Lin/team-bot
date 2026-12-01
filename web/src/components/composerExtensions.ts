/**
 * @fileoverview Tiptap extensions for the WYSIWYG chat composer:
 * CJK-friendly inline Markdown input rules (without underscore-italics that
 * mangle snake_case identifiers) and chat-native Enter / Shift+Enter keymaps.
 */
import {Extension, Mark, markInputRule} from '@tiptap/react';
import type {AnyExtension, Editor} from '@tiptap/react';
import {Placeholder} from '@tiptap/extensions/placeholder';
import StarterKit from '@tiptap/starter-kit';

function withMarkRule(ext: AnyExtension, find: RegExp, getAttributes?: (match: RegExpMatchArray) => Record<string, unknown>): AnyExtension {
  return (ext as Mark).extend({
    addInputRules() {
      return [markInputRule({find, type: this.type, ...(getAttributes ? {getAttributes} : {})})];
    },
  });
}

/**
 * Customizes StarterKit marks so inline Markdown (`**bold**`, `*italic*`,
 * `` `code` ``, `~~strike~~`, `[text](url)`) triggers immediately even right
 * after CJK characters without requiring a leading space, while keeping
 * `snake_case` / `__dunder__` identifiers untouched.
 */
function buildChatStarterKit() {
  return StarterKit.extend({
    addExtensions() {
      const base = (this.parent?.() ?? []) as AnyExtension[];
      return base
        .filter((ext) => ext.name !== 'trailingNode')
        .map((ext) => {
        switch (ext.name) {
          case 'bold':
            return withMarkRule(ext, /(?<!\*)\*\*([^*\s](?:[^*]*?[^*\s])?)\*\*$/);
          case 'italic':
            return withMarkRule(ext, /(?<!\*)\*([^*\s](?:[^*]*?[^*\s])?)\*(?!\*)$/);
          case 'code':
            return withMarkRule(ext, /(?<!`)`([^`]+)`(?!`)$/);
          case 'strike':
            return withMarkRule(ext, /(?<!~)~~([^~\s](?:[^~]*?[^~\s])?)~~$/);
          case 'link':
            return withMarkRule(ext, /\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)$/, (m) => ({href: m[2]}));
          default:
            return ext;
        }
      });
    },
  }).configure({
    heading: {levels: [1, 2, 3]},
    underline: false,
    trailingNode: false,
    link: {
      openOnClick: false,
      autolink: true,
      HTMLAttributes: {
        rel: 'noopener noreferrer',
        target: '_blank',
      },
    },
  });
}

/** Converts a paragraph containing only ```` ```lang ```` into a live code block. */
function tryStartCodeFence(editor: Editor): boolean {
  const {$from, empty} = editor.state.selection;
  if (!empty || $from.parent.type.name !== 'paragraph') return false;
  const text = $from.parent.textContent;
  const match = /^```([a-zA-Z0-9_+-]*)$/.exec(text);
  if (!match) return false;
  const start = $from.before();
  const end = $from.after();
  return editor
    .chain()
    .deleteRange({from: start + 1, to: end - 1})
    .setCodeBlock({language: match[1] || ''})
    .run();
}

export interface ChatKeymapCallbacks {
  onSend(): void;
  onEscape(): void;
  interceptKeyDown?: (e: KeyboardEvent) => boolean;
}

/** Flushes any pending DOMObserver mutations before reading/acting on Enter. */
function flushDomObserver(editor: Editor) {
  const view = editor.view as unknown as {domObserver?: {flush(): void}};
  view.domObserver?.flush();
}

/** Creates the complete Tiptap extension list for the WYSIWYG chat composer. */
export function createComposerExtensions(
  placeholderRef: {current: string},
  callbacksRef: {current: ChatKeymapCallbacks},
): AnyExtension[] {
  const ChatKeymap = Extension.create({
    name: 'chatKeymap',
    priority: 1000,
    addKeyboardShortcuts() {
      return {
        Enter: ({editor}) => {
          if (editor.view.composing) return false;
          flushDomObserver(editor);
          // Turning ```lang + Enter into a live fenced code block.
          if (tryStartCodeFence(editor)) return true;
          // Inside a code block, Enter inserts a newline; double-Enter on an empty
          // trailing line exits the code block into a fresh paragraph below.
          if (editor.isActive('codeBlock')) {
            const {$from, empty} = editor.state.selection;
            const text = $from.parent.textContent;
            if (empty && $from.parentOffset === text.length && text.endsWith('\n')) {
              return editor
                .chain()
                .command(({tr, state}) => {
                  const pos = state.selection.$from.pos;
                  tr.delete(pos - 1, pos);
                  return true;
                })
                .exitCode()
                .run();
            }
            return editor.commands.newlineInCode();
          }
          callbacksRef.current.onSend();
          return true;
        },
        'Shift-Enter': ({editor}) => {
          if (editor.view.composing) return false;
          if (tryStartCodeFence(editor)) return true;
          if (editor.isActive('codeBlock')) {
            return editor.commands.newlineInCode();
          }
          if (editor.isActive('listItem')) {
            const {$from} = editor.state.selection;
            if ($from.parent.textContent.length === 0) {
              return editor.commands.liftListItem('listItem');
            }
            return editor.commands.splitListItem('listItem');
          }
          if (editor.isActive('blockquote')) {
            const {$from} = editor.state.selection;
            if ($from.parent.textContent.length === 0) {
              return editor.commands.lift('blockquote');
            }
            return editor.commands.splitBlock();
          }
          return editor.commands.splitBlock();
        },
        'Mod-Enter': () => {
          callbacksRef.current.onSend();
          return true;
        },
        'Mod-e': ({editor}) => editor.commands.toggleCode(),
        Tab: ({editor}) => {
          if (editor.isActive('listItem')) {
            return editor.commands.sinkListItem('listItem');
          }
          if (editor.isActive('codeBlock')) {
            return editor.commands.insertContent('  ');
          }
          return false;
        },
        'Shift-Tab': ({editor}) => {
          if (editor.isActive('listItem')) {
            return editor.commands.liftListItem('listItem');
          }
          return false;
        },
        Escape: () => {
          callbacksRef.current.onEscape();
          return false;
        },
      };
    },
  });

  return [
    buildChatStarterKit(),
    Placeholder.configure({
      placeholder: () => placeholderRef.current,
    }),
    ChatKeymap,
  ];
}
