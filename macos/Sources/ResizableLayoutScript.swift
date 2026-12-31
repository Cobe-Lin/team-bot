import Foundation

enum ResizableLayoutScript {
    static let source: String = #"""
    (function() {
      if (window.__tbResizableInstalled) return;
      window.__tbResizableInstalled = true;

      var NAV_WIDTH_KEY = 'tb_layout_nav_w_v1';
      var NAV_COLLAPSED_KEY = 'tb_layout_nav_collapsed_v1';
      var CHAT_WIDTH_KEY = 'tb_layout_chatlist_w_v1';

      var DEFAULT_NAV_W = 224;
      var MIN_NAV_W = 164;
      var MAX_NAV_W = 380;
      var SNAP_COLLAPSE_W = 126;
      var COLLAPSED_NAV_W = 64;

      var DEFAULT_CHAT_W = 320;
      var MIN_CHAT_W = 215;
      var MAX_CHAT_W = 580;

      function readInt(key, fallback, minV, maxV) {
        try {
          var v = parseInt(localStorage.getItem(key) || '', 10);
          if (!isNaN(v)) return Math.max(minV, Math.min(maxV, v));
        } catch (e) {}
        return fallback;
      }

      function readBool(key, fallback) {
        try {
          var raw = localStorage.getItem(key);
          if (raw === '1') return true;
          if (raw === '0') return false;
        } catch (e) {}
        return fallback;
      }

      function writeStorage(key, val) {
        try { localStorage.setItem(key, String(val)); } catch (e) {}
      }

      var navWidth = readInt(NAV_WIDTH_KEY, DEFAULT_NAV_W, MIN_NAV_W, MAX_NAV_W);
      var navCollapsed = readBool(NAV_COLLAPSED_KEY, false);
      var chatWidth = readInt(CHAT_WIDTH_KEY, DEFAULT_CHAT_W, MIN_CHAT_W, MAX_CHAT_W);

      function applyVars() {
        var root = document.documentElement;
        if (!root) return;
        root.style.setProperty('--tb-nav-w', (navCollapsed ? COLLAPSED_NAV_W : navWidth) + 'px');
        root.setAttribute('data-tb-nav-collapsed', navCollapsed ? '1' : '0');
        root.style.setProperty('--tb-chatlist-w', chatWidth + 'px');
        root.setAttribute('data-tb-chatlist-narrow', chatWidth < 268 ? '1' : '0');
      }

      applyVars();

      var CSS_TEXT = [
        '@media (min-width: 1024px) {',
        '  div.flex.h-dvh > aside {',
        '    width: var(--tb-nav-w, 224px) !important;',
        '    min-width: var(--tb-nav-w, 224px) !important;',
        '    max-width: var(--tb-nav-w, 224px) !important;',
        '    transition: none;',
        '  }',
        '  html[data-tb-nav-collapsed="1"] div.flex.h-dvh > aside > p:first-child {',
        '    padding: 16px 0 !important;',
        '    display: flex !important;',
        '    justify-content: center !important;',
        '  }',
        '  html[data-tb-nav-collapsed="1"] div.flex.h-dvh > aside > p:first-child > a {',
        '    font-size: 0 !important;',
        '    gap: 0 !important;',
        '    justify-content: center !important;',
        '  }',
        '  html[data-tb-nav-collapsed="1"] div.flex.h-dvh > aside > button[aria-label="快捷跳转"] {',
        '    margin: 0 auto 12px auto !important;',
        '    width: 40px !important;',
        '    height: 36px !important;',
        '    padding: 0 !important;',
        '    justify-content: center !important;',
        '  }',
        '  html[data-tb-nav-collapsed="1"] div.flex.h-dvh > aside > button[aria-label="快捷跳转"] > span,',
        '  html[data-tb-nav-collapsed="1"] div.flex.h-dvh > aside > button[aria-label="快捷跳转"] > kbd {',
        '    display: none !important;',
        '  }',
        '  html[data-tb-nav-collapsed="1"] div.flex.h-dvh > aside > nav {',
        '    padding-left: 8px !important;',
        '    padding-right: 8px !important;',
        '    overflow-x: hidden !important;',
        '  }',
        '  html[data-tb-nav-collapsed="1"] div.flex.h-dvh > aside > nav > div > div > p {',
        '    display: none !important;',
        '  }',
        '  html[data-tb-nav-collapsed="1"] div.flex.h-dvh > aside > nav > div > div + div {',
        '    border-top: 1px solid var(--color-slate-200, #e4e4e7);',
        '    padding-top: 8px;',
        '    margin-top: 8px !important;',
        '  }',
        '  html[data-tb-nav-collapsed="1"] div.flex.h-dvh > aside > nav ul li a {',
        '    justify-content: center !important;',
        '    padding: 10px 0 !important;',
        '    gap: 0 !important;',
        '    position: relative !important;',
        '  }',
        '  html[data-tb-nav-collapsed="1"] div.flex.h-dvh > aside > nav ul li a > svg {',
        '    flex-shrink: 0 !important;',
        '  }',
        '  html[data-tb-nav-collapsed="1"] div.flex.h-dvh > aside > nav ul li a > span.flex-1 {',
        '    display: none !important;',
        '  }',
        '  html[data-tb-nav-collapsed="1"] div.flex.h-dvh > aside > nav ul li a > span[aria-label*="未读"] {',
        '    position: absolute !important;',
        '    top: 2px !important;',
        '    right: 2px !important;',
        '    min-width: 16px !important;',
        '    height: 16px !important;',
        '    line-height: 16px !important;',
        '    font-size: 10px !important;',
        '    padding: 0 4px !important;',
        '  }',
        '  html[data-tb-nav-collapsed="1"] div.flex.h-dvh > aside > div:last-child {',
        '    padding: 10px 4px !important;',
        '    display: flex !important;',
        '    flex-direction: column !important;',
        '    align-items: center !important;',
        '    gap: 6px !important;',
        '  }',
        '  html[data-tb-nav-collapsed="1"] div.flex.h-dvh > aside > div:last-child > div:first-child {',
        '    justify-content: center !important;',
        '  }',
        '  html[data-tb-nav-collapsed="1"] div.flex.h-dvh > aside > div:last-child > div:first-child > div.min-w-0 {',
        '    display: none !important;',
        '  }',
        '  html[data-tb-nav-collapsed="1"] div.flex.h-dvh > aside > div:last-child > div:nth-child(2) {',
        '    margin-top: 0 !important;',
        '    flex-direction: column !important;',
        '    align-items: center !important;',
        '    gap: 4px !important;',
        '  }',
        '  html[data-tb-nav-collapsed="1"] div.flex.h-dvh > aside > div:last-child > div:nth-child(2) > div {',
        '    flex-direction: column !important;',
        '    align-items: center !important;',
        '  }',
        '  html[data-tb-nav-collapsed="1"] div.flex.h-dvh > aside > div:last-child > div:nth-child(2) > button {',
        '    padding: 2px 6px !important;',
        '    font-size: 11px !important;',
        '  }',
        '}',
        '@media (min-width: 768px) {',
        '  main > div.flex.h-full > section:first-child {',
        '    width: var(--tb-chatlist-w, 320px) !important;',
        '    min-width: 215px !important;',
        '    max-width: 580px !important;',
        '  }',
        '  html[data-tb-chatlist-narrow="1"] main > div.flex.h-full > section:first-child > div > div:first-child {',
        '    padding-left: 10px !important;',
        '    padding-right: 10px !important;',
        '  }',
        '}',
        '.tb-col-splitter {',
        '  position: fixed;',
        '  top: 0;',
        '  bottom: 0;',
        '  width: 10px;',
        '  margin-left: -5px;',
        '  cursor: col-resize;',
        '  z-index: 25;',
        '  user-select: none;',
        '  -webkit-user-select: none;',
        '}',
        '.tb-col-splitter::after {',
        '  content: "";',
        '  position: absolute;',
        '  top: 0;',
        '  bottom: 0;',
        '  left: 4px;',
        '  width: 2px;',
        '  background: transparent;',
        '  transition: background-color 0.12s ease;',
        '}',
        '.tb-col-splitter:hover::after,',
        '.tb-col-splitter.tb-dragging::after {',
        '  background: #3b82f6;',
        '}',
        '.tb-nav-collapse-pill {',
        '  position: absolute;',
        '  top: 52px;',
        '  left: -7px;',
        '  width: 22px;',
        '  height: 22px;',
        '  border-radius: 9999px;',
        '  border: 1px solid var(--color-slate-300, #d4d4d8);',
        '  background: var(--color-white, #ffffff);',
        '  color: var(--color-slate-600, #52525b);',
        '  display: flex;',
        '  align-items: center;',
        '  justify-content: center;',
        '  cursor: pointer;',
        '  opacity: 0;',
        '  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.12);',
        '  transition: opacity 0.14s ease, transform 0.14s ease;',
        '  padding: 0;',
        '}',
        '.tb-col-splitter:hover .tb-nav-collapse-pill,',
        'html[data-tb-nav-collapsed="1"] .tb-col-splitter:hover .tb-nav-collapse-pill {',
        '  opacity: 1;',
        '}',
        '.tb-nav-collapse-pill:hover {',
        '  transform: scale(1.08);',
        '  color: var(--color-slate-900, #111113);',
        '}',
        'body.tb-is-resizing, body.tb-is-resizing * {',
        '  cursor: col-resize !important;',
        '  user-select: none !important;',
        '  -webkit-user-select: none !important;',
        '}'
      ].join('\n');

      var navSplitter = null;
      var collapseBtn = null;
      var chatSplitter = null;
      var draggingKind = null;

      function ensureStylesAndHandles() {
        if (!document.head || !document.body) return false;
        if (!document.getElementById('tb-resizable-layout-style')) {
          var st = document.createElement('style');
          st.id = 'tb-resizable-layout-style';
          st.textContent = CSS_TEXT;
          document.head.appendChild(st);
        }
        if (!navSplitter) {
          navSplitter = document.createElement('div');
          navSplitter.id = 'tb-splitter-nav';
          navSplitter.className = 'tb-col-splitter';
          navSplitter.title = '左右拖动调整导航栏宽度（向左拖到底或双击可折叠为纯图标）';

          collapseBtn = document.createElement('button');
          collapseBtn.type = 'button';
          collapseBtn.className = 'tb-nav-collapse-pill';
          collapseBtn.addEventListener('mousedown', function(ev) {
            ev.stopPropagation();
          });
          collapseBtn.addEventListener('click', function(ev) {
            ev.preventDefault();
            ev.stopPropagation();
            toggleNavCollapsed();
          });
          navSplitter.appendChild(collapseBtn);

          navSplitter.addEventListener('mousedown', function(ev) {
            if (ev.button !== 0) return;
            ev.preventDefault();
            startDrag('nav');
          });
          navSplitter.addEventListener('dblclick', function(ev) {
            ev.preventDefault();
            toggleNavCollapsed();
          });
          document.body.appendChild(navSplitter);
        }

        if (!chatSplitter) {
          chatSplitter = document.createElement('div');
          chatSplitter.id = 'tb-splitter-chats';
          chatSplitter.className = 'tb-col-splitter';
          chatSplitter.title = '左右拖动调整会话列表宽度（双击恢复默认宽度）';
          chatSplitter.addEventListener('mousedown', function(ev) {
            if (ev.button !== 0) return;
            ev.preventDefault();
            startDrag('chats');
          });
          chatSplitter.addEventListener('dblclick', function(ev) {
            ev.preventDefault();
            chatWidth = DEFAULT_CHAT_W;
            writeStorage(CHAT_WIDTH_KEY, chatWidth);
            applyVars();
            syncPositions();
          });
          document.body.appendChild(chatSplitter);
        }
        updateCollapseIcon();
        return true;
      }

      function updateCollapseIcon() {
        if (!collapseBtn) return;
        collapseBtn.title = navCollapsed ? '展开导航栏文字 (⌘\\)' : '收起为仅显示图标 (⌘\\)';
        collapseBtn.innerHTML = navCollapsed
          ? '<svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M6 3.5L10.5 8L6 12.5"/></svg>'
          : '<svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10 3.5L5.5 8L10 12.5"/></svg>';
      }

      function toggleNavCollapsed() {
        navCollapsed = !navCollapsed;
        writeStorage(NAV_COLLAPSED_KEY, navCollapsed ? '1' : '0');
        applyVars();
        updateCollapseIcon();
        syncTooltips();
        syncPositions();
      }
      window.__tbToggleNav = toggleNavCollapsed;

      function syncTooltips() {
        var aside = document.querySelector('div.flex.h-dvh > aside');
        if (!aside) return;
        var quick = aside.querySelector('button[aria-label="快捷跳转"]');
        if (quick && !quick.title) quick.title = '快捷跳转 (⌘K)';

        var links = aside.querySelectorAll('nav ul li a');
        for (var i = 0; i < links.length; i++) {
          var a = links[i];
          var lbl = a.querySelector('span.flex-1');
          var txt = lbl ? (lbl.textContent || '').trim() : '';
          if (txt) {
            a.title = navCollapsed ? txt : '';
          }
        }

        var userBox = aside.lastElementChild;
        if (userBox) {
          var avatar = userBox.querySelector('span[aria-hidden]');
          var info = userBox.querySelector('div.min-w-0');
          if (avatar && info) {
            var ps = info.querySelectorAll('p');
            var summary = [];
            for (var j = 0; j < ps.length; j++) {
              var t = (ps[j].textContent || '').trim();
              if (t) summary.push(t);
            }
            avatar.title = summary.join(' · ');
          }
        }
      }

      function syncPositions() {
        if (!ensureStylesAndHandles()) return;
        var hasModal = Boolean(document.querySelector('[role="dialog"]'));

        // 1. Left navigation aside
        var aside = document.querySelector('div.flex.h-dvh > aside');
        if (aside && !hasModal) {
          var ar = aside.getBoundingClientRect();
          if (ar.width > 0 && ar.height > 0) {
            navSplitter.style.display = 'block';
            navSplitter.style.left = Math.round(ar.right) + 'px';
            navSplitter.style.top = Math.round(ar.top) + 'px';
            navSplitter.style.height = Math.round(ar.height) + 'px';
          } else {
            navSplitter.style.display = 'none';
          }
        } else if (navSplitter) {
          navSplitter.style.display = 'none';
        }

        // 2. Middle chat list column (only when both chat list & chat pane are visible side-by-side)
        var chatSections = document.querySelectorAll('main > div.flex.h-full > section');
        if (chatSections.length >= 2 && !hasModal) {
          var s1 = chatSections[0].getBoundingClientRect();
          var s2 = chatSections[1].getBoundingClientRect();
          if (s1.width > 0 && s2.width > 0 && s2.left >= s1.right - 4) {
            chatSplitter.style.display = 'block';
            chatSplitter.style.left = Math.round(s1.right) + 'px';
            chatSplitter.style.top = Math.round(s1.top) + 'px';
            chatSplitter.style.height = Math.round(s1.height) + 'px';
          } else {
            chatSplitter.style.display = 'none';
          }
        } else if (chatSplitter) {
          chatSplitter.style.display = 'none';
        }
      }

      function startDrag(kind) {
        draggingKind = kind;
        document.body.classList.add('tb-is-resizing');
        if (kind === 'nav' && navSplitter) navSplitter.classList.add('tb-dragging');
        if (kind === 'chats' && chatSplitter) chatSplitter.classList.add('tb-dragging');
      }

      function onMouseMove(ev) {
        if (!draggingKind) return;
        if (draggingKind === 'nav') {
          var x = ev.clientX;
          if (x < SNAP_COLLAPSE_W) {
            if (!navCollapsed) {
              navCollapsed = true;
              writeStorage(NAV_COLLAPSED_KEY, '1');
              updateCollapseIcon();
              syncTooltips();
            }
          } else {
            if (navCollapsed) {
              navCollapsed = false;
              writeStorage(NAV_COLLAPSED_KEY, '0');
              updateCollapseIcon();
              syncTooltips();
            }
            var maxAllowed = Math.min(MAX_NAV_W, Math.max(MIN_NAV_W, window.innerWidth - 520));
            navWidth = Math.max(MIN_NAV_W, Math.min(maxAllowed, Math.round(x)));
            writeStorage(NAV_WIDTH_KEY, navWidth);
          }
          applyVars();
          syncPositions();
        } else if (draggingKind === 'chats') {
          var s1El = document.querySelector('main > div.flex.h-full > section:first-child');
          if (!s1El) return;
          var leftEdge = s1El.getBoundingClientRect().left;
          var rawW = Math.round(ev.clientX - leftEdge);
          var maxChatAllowed = Math.min(MAX_CHAT_W, Math.max(MIN_CHAT_W, window.innerWidth - leftEdge - 320));
          chatWidth = Math.max(MIN_CHAT_W, Math.min(maxChatAllowed, rawW));
          writeStorage(CHAT_WIDTH_KEY, chatWidth);
          applyVars();
          syncPositions();
        }
      }

      function stopDrag() {
        if (!draggingKind) return;
        draggingKind = null;
        document.body.classList.remove('tb-is-resizing');
        if (navSplitter) navSplitter.classList.remove('tb-dragging');
        if (chatSplitter) chatSplitter.classList.remove('tb-dragging');
        syncPositions();
      }

      window.addEventListener('mousemove', onMouseMove, true);
      window.addEventListener('mouseup', stopDrag, true);
      window.addEventListener('blur', stopDrag);
      window.addEventListener('resize', function() {
        syncPositions();
      });

      window.addEventListener('keydown', function(ev) {
        if ((ev.metaKey || ev.ctrlKey) && !ev.shiftKey && !ev.altKey && ev.key === '\\') {
          ev.preventDefault();
          toggleNavCollapsed();
        }
      });

      var rafPending = false;
      function scheduleSync() {
        if (rafPending) return;
        rafPending = true;
        requestAnimationFrame(function() {
          rafPending = false;
          syncTooltips();
          syncPositions();
        });
      }

      function boot() {
        applyVars();
        ensureStylesAndHandles();
        scheduleSync();
        if (typeof MutationObserver === 'function' && document.body) {
          var mo = new MutationObserver(scheduleSync);
          mo.observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ['class'] });
        }
      }

      if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', boot);
      } else {
        boot();
      }
    })();
    """#
}
