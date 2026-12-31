import Cocoa
import UserNotifications
import WebKit

struct ServerLiveStatus: Equatable {
    var hasApiSync: Bool = false
    var apiUnread: Int = 0
    var titleUnread: Int = 0
    var unseenEvents: Int = 0
    var busyCount: Int = 0

    var effectiveUnread: Int {
        let base = hasApiSync ? apiUnread : titleUnread
        return max(base, unseenEvents)
    }
}

final class WebSessionManager: NSObject {
    let containerView = NSView()

    var onNavigationStateChange: (() -> Void)?
    var onStatusSummaryChange: (() -> Void)?
    var onPageLoadError: ((ServerEndpoint, String) -> Void)?
    var onPageLoadSuccess: ((ServerEndpoint) -> Void)?
    /// Returns true when the given server is currently visible to the user in an active foreground window.
    var isServerActivelyViewed: ((String) -> Bool)?

    private var webViews: [String: WKWebView] = [:]
    private var endpointById: [String: ServerEndpoint] = [:]
    private var titleObservations: [String: NSKeyValueObservation] = [:]
    private(set) var liveStatus: [String: ServerLiveStatus] = [:]
    private(set) var lastAlertServerId: String?
    private var activeServerId: String?

    var activeWebView: WKWebView? {
        guard let id = activeServerId else { return nil }
        return webViews[id]
    }

    var activeServerUnread: Int {
        guard let id = activeServerId else { return 0 }
        return liveStatus[id]?.effectiveUnread ?? 0
    }

    var activeServerBusy: Int {
        guard let id = activeServerId else { return 0 }
        return liveStatus[id]?.busyCount ?? 0
    }

    func status(for serverId: String) -> ServerLiveStatus {
        liveStatus[serverId] ?? ServerLiveStatus()
    }

    /// Pre-creates hidden WKWebViews in the background so logged-in servers keep live WebSockets
    /// and push cross-server notifications immediately after app launch.
    func prewarmServers(_ servers: [ServerEndpoint], localBackendReady: Bool) {
        for ep in servers {
            if ep.isBuiltinLocal && !localBackendReady {
                continue
            }
            endpointById[ep.id] = ep
            guard webViews[ep.id] == nil else { continue }
            let isCurrent = (ep.id == activeServerId)
            let wv = makeWebView(for: ep, initiallyBackground: !isCurrent)
            wv.isHidden = !isCurrent
            webViews[ep.id] = wv
            attachIfNeeded(wv)
            if let url = ep.baseURL {
                wv.load(URLRequest(url: url))
            }
        }
    }

    func showServer(_ endpoint: ServerEndpoint) {
        endpointById[endpoint.id] = endpoint
        activeServerId = endpoint.id

        let wv: WKWebView
        let isNew: Bool
        if let existing = webViews[endpoint.id] {
            wv = existing
            isNew = false
        } else {
            wv = makeWebView(for: endpoint, initiallyBackground: false)
            webViews[endpoint.id] = wv
            isNew = true
        }

        for (id, view) in webViews {
            view.isHidden = (id != endpoint.id)
        }
        attachIfNeeded(wv)

        if isNew || wv.url == nil {
            if let url = endpoint.baseURL {
                wv.load(URLRequest(url: url))
            }
        }

        clearUnseenAlerts(for: endpoint.id)
        syncForegroundVisibilityFlags()
        publishStatusChanges()
        onNavigationStateChange?()
    }

    /// Updates each server WebView's background flag whenever active server or app/window visibility changes.
    func syncForegroundVisibilityFlags() {
        for (id, wv) in webViews {
            let activelyViewed = isServerActivelyViewed?(id) ?? (id == activeServerId && NSApp.isActive)
            let bgLiteral = activelyViewed ? "false" : "true"
            wv.evaluateJavaScript("window.__tbSetBackground && window.__tbSetBackground(\(bgLiteral));", completionHandler: nil)
            if activelyViewed {
                clearUnseenAlerts(for: id)
            }
        }
    }

    func clearUnseenAlerts(for serverId: String) {
        var st = liveStatus[serverId] ?? ServerLiveStatus()
        if st.unseenEvents != 0 {
            st.unseenEvents = 0
            liveStatus[serverId] = st
            if lastAlertServerId == serverId {
                lastAlertServerId = liveStatus.first(where: { $0.key != activeServerId && $0.value.effectiveUnread > 0 })?.key
            }
            publishStatusChanges()
        }
    }

    func reloadActive(endpoint: ServerEndpoint) {
        endpointById[endpoint.id] = endpoint
        guard let wv = webViews[endpoint.id] else {
            showServer(endpoint)
            return
        }
        if wv.url == nil, let base = endpoint.baseURL {
            wv.load(URLRequest(url: base))
        } else {
            wv.reload()
        }
    }

    func removeSession(id: String) {
        titleObservations[id]?.invalidate()
        titleObservations.removeValue(forKey: id)
        liveStatus.removeValue(forKey: id)
        if lastAlertServerId == id {
            lastAlertServerId = nil
        }
        if let wv = webViews.removeValue(forKey: id) {
            wv.configuration.userContentController.removeAllScriptMessageHandlers()
            wv.removeFromSuperview()
        }
        endpointById.removeValue(forKey: id)
        publishStatusChanges()
    }

    private func attachIfNeeded(_ wv: WKWebView) {
        guard wv.superview == nil else { return }
        wv.translatesAutoresizingMaskIntoConstraints = false
        containerView.addSubview(wv)
        NSLayoutConstraint.activate([
            wv.leadingAnchor.constraint(equalTo: containerView.leadingAnchor),
            wv.trailingAnchor.constraint(equalTo: containerView.trailingAnchor),
            wv.topAnchor.constraint(equalTo: containerView.topAnchor),
            wv.bottomAnchor.constraint(equalTo: containerView.bottomAnchor),
        ])
    }

    private func makeWebView(for endpoint: ServerEndpoint, initiallyBackground: Bool) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()
        config.preferences.javaScriptCanOpenWindowsAutomatically = true

        let controller = WKUserContentController()
        let handler = ServerScriptHandler(target: self, serverId: endpoint.id)
        controller.add(handler, name: "teamBotNotify")
        controller.add(handler, name: "teamBotClipboard")
        controller.add(handler, name: "teamBotServerSync")
        controller.add(handler, name: "teamBotIncomingMessage")

        let initBg = initiallyBackground ? "true" : "false"
        let bridgeJS = """
        (function() {
          try {
            window.__tbBg = \(initBg);
            var currentUserId = null;
            var chatTitles = {};
            var lastChats = [];
            var apiBusyChatIds = new Set();
            var liveBusyKeys = new Set();
            var deferredReads = new Set();
            var notifiedMsgIds = new Set();
            var lastAuthHeaders = {};

            function post(name, payload) {
              try {
                var h = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers[name];
                if (h) h.postMessage(payload);
              } catch (e) {}
            }

            function openChatId() {
              var m = /^\\/chats\\/(\\d+)/.exec(window.location.pathname || '');
              return m ? Number(m[1]) : null;
            }

            function streamingBotsInChat(chatId) {
              var prefix = String(chatId) + ':';
              var n = 0;
              liveBusyKeys.forEach(function(k) {
                if (String(k).indexOf(prefix) === 0) n += 1;
              });
              return n;
            }

            function reportSync() {
              // Always exclude the currently open chat route from apiUnread (matching web/src/unread.tsx),
              // because the backend counts in-flight `streaming` placeholder rows in `c.unread`.
              // Finished messages that arrive while the user is away are tracked accurately via `unseenEvents`.
              var activeId = openChatId();
              var unread = 0;
              var busyChats = new Set(apiBusyChatIds);
              liveBusyKeys.forEach(function(k) {
                var cid = Number(String(k).split(':')[0]);
                if (cid) busyChats.add(cid);
              });

              for (var i = 0; i < lastChats.length; i++) {
                var c = lastChats[i];
                if (!c) continue;
                if (c.title && typeof c.id === 'number') chatTitles[c.id] = String(c.title);
                if (typeof c.unread === 'number' && c.id !== activeId) {
                  unread += Math.max(0, c.unread);
                }
              }
              post('teamBotServerSync', { unread: unread, busy: busyChats.size });
            }

            var origFetch = window.fetch;
            function extractAuthHeaders(input, init) {
              var out = {};
              try {
                var h = (init && init.headers) || (input && input.headers);
                if (!h) return out;
                if (typeof h.get === 'function') {
                  var a = h.get('Authorization') || h.get('authorization');
                  if (a) out['Authorization'] = a;
                } else if (Array.isArray(h)) {
                  for (var i = 0; i < h.length; i++) {
                    if (h[i] && String(h[i][0]).toLowerCase() === 'authorization') {
                      out['Authorization'] = h[i][1];
                    }
                  }
                } else if (typeof h === 'object') {
                  var authVal = h['Authorization'] || h['authorization'];
                  if (authVal) out['Authorization'] = authVal;
                }
              } catch (e) {}
              return out;
            }

            // Excludes still-streaming placeholder replies from a busy chat's unread count
            // so running bots show as "running" (green dot) until their reply actually finishes.
            function sanitizeChatsUnread(list, authHeaders) {
              if (!Array.isArray(list) || typeof origFetch !== 'function') {
                return Promise.resolve(list);
              }
              var tasks = list.map(function(c) {
                if (!c || !c.busy || typeof c.unread !== 'number' || c.unread <= 0 || typeof c.id !== 'number') {
                  return Promise.resolve(c);
                }
                var lim = Math.min(200, Math.max(40, c.unread + 15));
                return origFetch('/api/chats/' + c.id + '/messages?limit=' + lim, {
                  method: 'GET',
                  headers: authHeaders,
                  credentials: 'same-origin'
                }).then(function(r) {
                  return r && r.ok ? r.json() : null;
                }).then(function(msgs) {
                  if (!Array.isArray(msgs)) return c;
                  var remaining = c.unread;
                  var finished = 0;
                  for (var i = msgs.length - 1; i >= 0 && remaining > 0; i--) {
                    var m = msgs[i];
                    if (!m) continue;
                    if (currentUserId != null && m.user_id === currentUserId) continue;
                    remaining -= 1;
                    if (m.status !== 'streaming') {
                      finished += 1;
                    }
                  }
                  var copy = Object.assign({}, c);
                  copy.unread = finished;
                  return copy;
                }).catch(function() {
                  return c;
                });
              });
              return Promise.all(tasks);
            }

            if (typeof origFetch === 'function') {
              window.fetch = function(input, init) {
                var url = typeof input === 'string' ? input : (input && input.url ? input.url : '');
                var method = ((init && init.method) || (input && input.method) || 'GET').toUpperCase();
                var authHeaders = extractAuthHeaders(input, init);
                if (authHeaders['Authorization']) {
                  lastAuthHeaders = authHeaders;
                }

                // Prevent hidden background servers from silently marking open chats as read
                if (window.__tbBg && method === 'POST' && /\\/api\\/chats\\/\\d+\\/read(?:\\?|$)/.test(url)) {
                  deferredReads.add(url);
                  return Promise.resolve(new Response('{}', {
                    status: 200,
                    headers: { 'Content-Type': 'application/json' }
                  }));
                }

                return origFetch.apply(this, arguments).then(function(res) {
                  try {
                    if (res && res.ok) {
                      if (/\\/api\\/auth\\/(refresh|login|me)(?:\\?|$)/.test(url)) {
                        return res.clone().json().then(function(data) {
                          var u = data && (data.user || data);
                          if (u && typeof u.id === 'number') currentUserId = u.id;
                          if (data && typeof data.access_token === 'string' && data.access_token) {
                            lastAuthHeaders = { 'Authorization': 'Bearer ' + data.access_token };
                          }
                          return res;
                        }).catch(function() {
                          return res;
                        });
                      } else if (method === 'GET' && /\\/api\\/chats(?:\\?|$)/.test(url)) {
                        return res.clone().json().then(function(list) {
                          if (!Array.isArray(list)) return res;
                          return sanitizeChatsUnread(list, authHeaders).then(function(cleanList) {
                            lastChats = cleanList;
                            apiBusyChatIds.clear();
                            for (var i = 0; i < cleanList.length; i++) {
                              if (cleanList[i] && cleanList[i].busy && typeof cleanList[i].id === 'number') {
                                apiBusyChatIds.add(cleanList[i].id);
                              }
                            }
                            reportSync();
                            return new Response(JSON.stringify(cleanList), {
                              status: res.status,
                              statusText: res.statusText,
                              headers: { 'Content-Type': 'application/json' }
                            });
                          });
                        }).catch(function() {
                          return res;
                        });
                      }
                    }
                  } catch (e) {}
                  return res;
                });
              };
            }

            // Re-evaluate openChatId() immediately on SPA route changes (/chats/1 <-> /chats/2)
            try {
              var origPush = history.pushState;
              var origReplace = history.replaceState;
              if (typeof origPush === 'function') {
                history.pushState = function() {
                  var r = origPush.apply(this, arguments);
                  setTimeout(reportSync, 0);
                  return r;
                };
              }
              if (typeof origReplace === 'function') {
                history.replaceState = function() {
                  var r = origReplace.apply(this, arguments);
                  setTimeout(reportSync, 0);
                  return r;
                };
              }
              window.addEventListener('popstate', function() { setTimeout(reportSync, 0); });
            } catch (e) {}

            window.__tbSetBackground = function(isBg) {
              var next = Boolean(isBg);
              var wasBg = window.__tbBg;
              window.__tbBg = next;
              if (wasBg && !next && deferredReads.size > 0 && typeof origFetch === 'function') {
                var urls = Array.from(deferredReads);
                deferredReads.clear();
                Promise.all(urls.map(function(u) {
                  return origFetch(u, { method: 'POST', headers: lastAuthHeaders, credentials: 'same-origin' }).catch(function() {});
                })).then(function() {
                  origFetch('/api/chats', { headers: lastAuthHeaders, credentials: 'same-origin' })
                    .then(function(r) { return r && r.ok ? r.json() : null; })
                    .then(function(list) {
                      if (!Array.isArray(list)) return;
                      return sanitizeChatsUnread(list, lastAuthHeaders).then(function(cleanList) {
                        lastChats = cleanList;
                        reportSync();
                      });
                    }).catch(function() {});
                });
              } else {
                reportSync();
              }
            };

            // Intercept /api/ws realtime events so background servers push rich alerts immediately
            var OrigWS = window.WebSocket;
            if (typeof OrigWS === 'function') {
              const WrappedWS = function(url, protocols) {
                const ws = protocols !== undefined ? new OrigWS(url, protocols) : new OrigWS(url);
                try {
                  if (String(url || '').indexOf('/api/ws') !== -1) {
                    ws.addEventListener('message', function(ev) {
                      try {
                        var data = JSON.parse(String(ev.data || ''));
                        if (!data || !data.type || data.type === 'pong') return;

                        if (data.type === 'bot.status') {
                          var key = String(data.chat_id || '') + ':' + String(data.bot_id || '');
                          if (data.state && data.state !== 'idle') {
                            liveBusyKeys.add(key);
                          } else {
                            liveBusyKeys.delete(key);
                            if (typeof data.chat_id === 'number') {
                              var stillBusyInChat = false;
                              liveBusyKeys.forEach(function(k) {
                                if (String(k).indexOf(String(data.chat_id) + ':') === 0) stillBusyInChat = true;
                              });
                              if (!stillBusyInChat) apiBusyChatIds.delete(data.chat_id);
                            }
                          }
                          reportSync();
                          return;
                        }

                        if (data.type === 'message.created' || data.type === 'message.updated') {
                          var msg = data.message;
                          if (!msg || typeof msg.id !== 'number') return;
                          if (msg.kind === 'system' || msg.kind === 'recalled') return;
                          if (msg.user_id != null && currentUserId != null && msg.user_id === currentUserId) return;

                          if (msg.status === 'streaming') {
                            if (msg.bot_id != null) {
                              liveBusyKeys.add(String(msg.chat_id || '') + ':' + String(msg.bot_id));
                              reportSync();
                            }
                            return;
                          }

                          if (msg.bot_id != null) {
                            liveBusyKeys.delete(String(msg.chat_id || '') + ':' + String(msg.bot_id));
                            reportSync();
                          }

                          // Notify once per finished bot reply, approval request, draft, or teammate message
                          var shouldNotify = false;
                          if (data.type === 'message.created') {
                            shouldNotify = true;
                          } else if (data.type === 'message.updated' && msg.bot_id != null) {
                            shouldNotify = true;
                          }
                          if (!shouldNotify || notifiedMsgIds.has(msg.id)) return;
                          notifiedMsgIds.add(msg.id);
                          if (notifiedMsgIds.size > 400) {
                            var first = notifiedMsgIds.values().next().value;
                            notifiedMsgIds.delete(first);
                          }

                          var rawText = '';
                          if (msg.kind === 'approval' && msg.meta && msg.meta.summary) {
                            rawText = '请求审批：' + String(msg.meta.summary);
                          } else if (msg.kind === 'draft') {
                            rawText = '生成了草稿，等待确认：' + String(msg.content || '');
                          } else if (msg.status === 'error' && msg.meta && msg.meta.error) {
                            rawText = '执行出错：' + String(msg.meta.error);
                          } else {
                            rawText = String(msg.content || '');
                          }
                          var clean = rawText.replace(/\\s+/g, ' ').trim();
                          if (!clean && msg.meta && Array.isArray(msg.meta.attachments) && msg.meta.attachments.length > 0) {
                            clean = '[发送了附件] ' + String(msg.meta.attachments[0].filename || '');
                          }
                          post('teamBotIncomingMessage', {
                            msgId: msg.id,
                            chatId: msg.chat_id || 0,
                            chatTitle: chatTitles[msg.chat_id] || '',
                            sender: String(msg.sender_name || 'Team Bot'),
                            kind: String(msg.kind || 'text'),
                            status: String(msg.status || 'done'),
                            preview: clean.slice(0, 140)
                          });
                        }
                      } catch (e) {}
                    });
                  }
                } catch (e) {}
                return ws;
              };
              WrappedWS.prototype = OrigWS.prototype;
              WrappedWS.CONNECTING = OrigWS.CONNECTING;
              WrappedWS.OPEN = OrigWS.OPEN;
              WrappedWS.CLOSING = OrigWS.CLOSING;
              WrappedWS.CLOSED = OrigWS.CLOSED;
              window.WebSocket = WrappedWS;
            }

            if (!window.isSecureContext && window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.teamBotClipboard) {
              if (!navigator.clipboard) {
                navigator.clipboard = {};
              }
              navigator.clipboard.writeText = function(text) {
                post('teamBotClipboard', String(text ?? ''));
                return Promise.resolve();
              };
            }

            if (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.teamBotNotify) {
              const NativeNotification = function(title, options) {
                const body = (options && options.body) ? String(options.body) : '';
                post('teamBotNotify', { title: String(title || 'Team Bot'), body: body });
              };
              NativeNotification.permission = 'granted';
              NativeNotification.requestPermission = function(cb) {
                if (typeof cb === 'function') cb('granted');
                return Promise.resolve('granted');
              };
              window.Notification = NativeNotification;
            }
          } catch (e) {}
        })();
        """
        controller.addUserScript(WKUserScript(
            source: bridgeJS,
            injectionTime: .atDocumentStart,
            forMainFrameOnly: true
        ))
        controller.addUserScript(WKUserScript(
            source: ResizableLayoutScript.source,
            injectionTime: .atDocumentEnd,
            forMainFrameOnly: true
        ))
        config.userContentController = controller

        let wv = WKWebView(frame: containerView.bounds, configuration: config)
        wv.navigationDelegate = self
        wv.uiDelegate = self
        wv.allowsBackForwardNavigationGestures = true
        if #available(macOS 13.3, *) {
            wv.isInspectable = true
        }

        let serverId = endpoint.id
        titleObservations[serverId] = wv.observe(\.title, options: [.new]) { [weak self] view, _ in
            self?.handleTitleChange(serverId: serverId, title: view.title ?? "")
        }
        return wv
    }

    private func handleTitleChange(serverId: String, title: String) {
        let count = Self.parseUnreadCount(from: title)
        var st = liveStatus[serverId] ?? ServerLiveStatus()
        let prevEffective = st.effectiveUnread
        st.titleUnread = count
        liveStatus[serverId] = st
        publishStatusChanges()

        let activelyViewed = isServerActivelyViewed?(serverId) ?? (serverId == activeServerId && NSApp.isActive)
        if !st.hasApiSync, st.effectiveUnread > prevEffective, !activelyViewed, st.unseenEvents == 0 {
            lastAlertServerId = serverId
            let serverName = endpointById[serverId]?.name ?? "Team Bot"
            postNativeNotification(
                title: "[\(serverName)] 新消息提醒",
                body: "你有 \(st.effectiveUnread) 条未读消息或待处理事项",
                serverId: serverId
            )
        }
    }

    private func publishStatusChanges() {
        let current = activeServerUnread
        DispatchQueue.main.async {
            NSApp.dockTile.badgeLabel = current > 0 ? "\(current)" : nil
            self.onStatusSummaryChange?()
        }
    }

    private static func parseUnreadCount(from title: String) -> Int {
        let trimmed = title.trimmingCharacters(in: .whitespaces)
        guard trimmed.hasPrefix("("),
              let closeIdx = trimmed.firstIndex(of: ")") else {
            return 0
        }
        let raw = trimmed[trimmed.index(after: trimmed.startIndex)..<closeIdx]
        if raw == "99+" { return 99 }
        return Int(raw) ?? 0
    }

    private func endpoint(for webView: WKWebView) -> ServerEndpoint? {
        guard let pair = webViews.first(where: { $0.value === webView }) else { return nil }
        return endpointById[pair.key]
    }

    private func isSameServerOrigin(_ url: URL, as endpoint: ServerEndpoint?) -> Bool {
        guard let base = endpoint?.baseURL else { return false }
        let s1 = (url.scheme ?? "").lowercased()
        let s2 = (base.scheme ?? "").lowercased()
        let h1 = (url.host ?? "").lowercased()
        let h2 = (base.host ?? "").lowercased()
        let p1 = url.port ?? (s1 == "https" ? 443 : 80)
        let p2 = base.port ?? (s2 == "https" ? 443 : 80)
        return s1 == s2 && h1 == h2 && p1 == p2
    }

    func requestNotificationPermissionProactively() {
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .badge, .sound]) { _, _ in }
    }

    func postNativeNotification(title: String, body: String, serverId: String? = nil) {
        let center = UNUserNotificationCenter.current()
        center.requestAuthorization(options: [.alert, .badge, .sound]) { granted, _ in
            guard granted else { return }
            let content = UNMutableNotificationContent()
            content.title = title
            content.body = body.isEmpty ? "收到新消息" : body
            content.sound = .default
            if let serverId = serverId {
                content.userInfo = ["serverId": serverId]
            }
            let req = UNNotificationRequest(
                identifier: UUID().uuidString,
                content: content,
                trigger: nil
            )
            center.add(req, withCompletionHandler: nil)
        }
    }
}

private final class ServerScriptHandler: NSObject, WKScriptMessageHandler {
    weak var target: WebSessionManager?
    let serverId: String

    init(target: WebSessionManager, serverId: String) {
        self.target = target
        self.serverId = serverId
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        target?.handleScriptMessage(message, serverId: serverId)
    }
}

extension WebSessionManager {
    fileprivate func handleScriptMessage(_ message: WKScriptMessage, serverId: String) {
        switch message.name {
        case "teamBotClipboard":
            if let text = message.body as? String {
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(text, forType: .string)
            }
        case "teamBotNotify":
            if let dict = message.body as? [String: Any] {
                let title = (dict["title"] as? String) ?? "Team Bot"
                let body = (dict["body"] as? String) ?? ""
                postNativeNotification(title: title, body: body, serverId: serverId)
            }
        case "teamBotServerSync":
            guard let dict = message.body as? [String: Any] else { return }
            let unread = (dict["unread"] as? NSNumber)?.intValue ?? (dict["unread"] as? Int) ?? 0
            let busy = (dict["busy"] as? NSNumber)?.intValue ?? (dict["busy"] as? Int) ?? 0
            var st = liveStatus[serverId] ?? ServerLiveStatus()
            st.hasApiSync = true
            st.apiUnread = max(0, unread)
            st.busyCount = max(0, busy)
            liveStatus[serverId] = st
            publishStatusChanges()
        case "teamBotIncomingMessage":
            guard let dict = message.body as? [String: Any] else { return }
            let activelyViewed = isServerActivelyViewed?(serverId) ?? (serverId == activeServerId && NSApp.isActive)
            guard !activelyViewed else { return }

            var st = liveStatus[serverId] ?? ServerLiveStatus()
            st.unseenEvents += 1
            liveStatus[serverId] = st
            lastAlertServerId = serverId
            publishStatusChanges()

            let serverName = endpointById[serverId]?.name ?? "Team Bot"
            let sender = (dict["sender"] as? String) ?? "Team Bot"
            let chatTitle = (dict["chatTitle"] as? String) ?? ""
            let preview = (dict["preview"] as? String) ?? "有新回复"
            let header = chatTitle.isEmpty || chatTitle == sender
                ? "[\(serverName)] \(sender)"
                : "[\(serverName)] \(chatTitle) · \(sender)"
            postNativeNotification(title: header, body: preview, serverId: serverId)
        default:
            break
        }
    }
}

extension WebSessionManager: WKNavigationDelegate {
    func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationAction: WKNavigationAction,
        decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
    ) {
        if navigationAction.shouldPerformDownload {
            decisionHandler(.download)
            return
        }
        guard let url = navigationAction.request.url else {
            decisionHandler(.allow)
            return
        }
        let scheme = (url.scheme ?? "").lowercased()
        if scheme == "blob" || scheme == "data" || scheme == "about" {
            decisionHandler(.allow)
            return
        }
        if scheme != "http" && scheme != "https" {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
            return
        }
        let ep = endpoint(for: webView)
        if navigationAction.targetFrame?.isMainFrame == false || isSameServerOrigin(url, as: ep) {
            decisionHandler(.allow)
        } else {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
        }
    }

    func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationResponse: WKNavigationResponse,
        decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void
    ) {
        if let http = navigationResponse.response as? HTTPURLResponse,
           let disp = http.value(forHTTPHeaderField: "Content-Disposition"),
           disp.lowercased().contains("attachment") {
            decisionHandler(.download)
            return
        }
        if !navigationResponse.canShowMIMEType {
            decisionHandler(.download)
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        if let ep = endpoint(for: webView) {
            onPageLoadSuccess?(ep)
        }
        syncForegroundVisibilityFlags()
        onNavigationStateChange?()
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        let nsErr = error as NSError
        if nsErr.domain == NSURLErrorDomain && nsErr.code == NSURLErrorCancelled {
            return
        }
        // WebKit frame load interrupted by download
        if nsErr.domain == "WebKitErrorDomain" && nsErr.code == 102 {
            return
        }
        if let ep = endpoint(for: webView) {
            onPageLoadError?(ep, error.localizedDescription)
        }
        onNavigationStateChange?()
    }
}

extension WebSessionManager: WKDownloadDelegate {
    func download(
        _ download: WKDownload,
        decideDestinationUsing response: URLResponse,
        suggestedFilename: String,
        completionHandler: @escaping (URL?) -> Void
    ) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = suggestedFilename
        panel.canCreateDirectories = true
        if let downloadsDir = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first {
            panel.directoryURL = downloadsDir
        }
        let finish: (NSApplication.ModalResponse) -> Void = { result in
            if result == .OK, let target = panel.url {
                try? FileManager.default.removeItem(at: target)
                completionHandler(target)
            } else {
                completionHandler(nil)
            }
        }
        if let win = containerView.window {
            panel.beginSheetModal(for: win, completionHandler: finish)
        } else {
            finish(panel.runModal())
        }
    }

    func downloadDidFinish(_ download: WKDownload) {
        postNativeNotification(title: "下载完成", body: "文件已保存")
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        let alert = NSAlert()
        alert.alertStyle = .warning
        alert.messageText = "文件下载失败"
        alert.informativeText = error.localizedDescription
        alert.runModal()
    }
}

extension WebSessionManager: WKUIDelegate {
    func webView(
        _ webView: WKWebView,
        createWebViewWith configuration: WKWebViewConfiguration,
        for navigationAction: WKNavigationAction,
        windowFeatures: WKWindowFeatures
    ) -> WKWebView? {
        if let url = navigationAction.request.url {
            let ep = endpoint(for: webView)
            if isSameServerOrigin(url, as: ep) {
                webView.load(URLRequest(url: url))
            } else {
                NSWorkspace.shared.open(url)
            }
        }
        return nil
    }

    func webView(
        _ webView: WKWebView,
        runOpenPanelWith parameters: WKOpenPanelParameters,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping ([URL]?) -> Void
    ) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = parameters.allowsDirectories
        panel.canChooseFiles = true
        let finish: (NSApplication.ModalResponse) -> Void = { response in
            completionHandler(response == .OK ? panel.urls : nil)
        }
        if let win = webView.window {
            panel.beginSheetModal(for: win, completionHandler: finish)
        } else {
            finish(panel.runModal())
        }
    }

    func webView(
        _ webView: WKWebView,
        runJavaScriptAlertPanelWithMessage message: String,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping () -> Void
    ) {
        let alert = NSAlert()
        alert.messageText = "提示"
        alert.informativeText = message
        alert.addButton(withTitle: "确定")
        if let win = webView.window {
            alert.beginSheetModal(for: win) { _ in completionHandler() }
        } else {
            alert.runModal()
            completionHandler()
        }
    }

    func webView(
        _ webView: WKWebView,
        runJavaScriptConfirmPanelWithMessage message: String,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping (Bool) -> Void
    ) {
        let alert = NSAlert()
        alert.messageText = "确认操作"
        alert.informativeText = message
        alert.addButton(withTitle: "确定")
        alert.addButton(withTitle: "取消")
        if let win = webView.window {
            alert.beginSheetModal(for: win) { resp in
                completionHandler(resp == .alertFirstButtonReturn)
            }
        } else {
            completionHandler(alert.runModal() == .alertFirstButtonReturn)
        }
    }

    func webView(
        _ webView: WKWebView,
        runJavaScriptTextInputPanelWithPrompt prompt: String,
        defaultText: String?,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping (String?) -> Void
    ) {
        let alert = NSAlert()
        alert.messageText = prompt
        alert.addButton(withTitle: "确定")
        alert.addButton(withTitle: "取消")
        let input = NSTextField(frame: NSRect(x: 0, y: 0, width: 320, height: 24))
        input.stringValue = defaultText ?? ""
        alert.accessoryView = input
        if let win = webView.window {
            alert.beginSheetModal(for: win) { resp in
                completionHandler(resp == .alertFirstButtonReturn ? input.stringValue : nil)
            }
        } else {
            completionHandler(alert.runModal() == .alertFirstButtonReturn ? input.stringValue : nil)
        }
    }
}
