import Cocoa
import UserNotifications
import WebKit

private extension NSToolbarItem.Identifier {
    static let serverPicker = NSToolbarItem.Identifier("ServerPickerItem")
    static let crossServerAlert = NSToolbarItem.Identifier("CrossServerAlertItem")
    static let navControls = NSToolbarItem.Identifier("NavControlsItem")
    static let reloadPage = NSToolbarItem.Identifier("ReloadPageItem")
    static let openBrowser = NSToolbarItem.Identifier("OpenBrowserItem")
}

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, NSToolbarDelegate, NSMenuDelegate, UNUserNotificationCenterDelegate {
    private var window: NSWindow!
    private let sessionManager = WebSessionManager()
    private let store = ServerStore.shared
    private let supervisor = BackendSupervisor.shared

    private var serverPopup: NSPopUpButton!
    private var crossAlertToolbarItem: NSToolbarItem?
    private var crossAlertButton: NSButton!
    private var crossAlertTargetServerId: String?
    private var crossAlertRetriesLocal = false
    private var navSegment: NSSegmentedControl!

    private var overlayView: NSView!
    private var overlaySpinner: NSProgressIndicator!
    private var overlayTitleField: NSTextField!
    private var overlayDetailField: NSTextField!
    private var retryButton: NSButton!
    private var logsButton: NSButton!

    private var statusItem: NSStatusItem!
    private var statusMenu: NSMenu!
    private var serverMainMenu: NSMenu!

    func applicationDidFinishLaunching(_ notification: Notification) {
        if let appIcon = NSImage(named: "AppIcon") {
            NSApp.applicationIconImage = appIcon
        }
        UNUserNotificationCenter.current().delegate = self
        sessionManager.requestNotificationPermissionProactively()
        sessionManager.isServerActivelyViewed = { [weak self] serverId in
            guard let self = self else { return false }
            return serverId == self.store.selectedId && NSApp.isActive && (self.window?.isVisible == true)
        }

        setupMainMenu()
        setupMainWindow()
        setupStatusBarItem()

        store.onChange = { [weak self] in
            guard let self = self else { return }
            self.sessionManager.prewarmServers(self.store.servers, localBackendReady: self.supervisor.state.isReady)
            self.refreshServerMenus()
            self.activateSelectedServer()
            self.refreshCrossServerIndicators()
        }

        supervisor.onStateChange = { [weak self] state in
            guard let self = self else { return }
            if state.isReady {
                self.sessionManager.prewarmServers(self.store.servers, localBackendReady: true)
            }
            self.updateStatusBanner()
        }

        supervisor.onPortChange = { [weak self] port in
            guard let self = self else { return }
            if self.store.updateBuiltinLocalPort(port) {
                self.sessionManager.removeSession(id: ServerEndpoint.builtinLocalId)
                self.refreshServerMenus()
                if self.store.selectedServer.isBuiltinLocal {
                    if self.supervisor.state.isReady {
                        self.activateSelectedServer()
                    }
                } else if self.supervisor.state.isReady {
                    self.sessionManager.prewarmServers(self.store.servers, localBackendReady: true)
                }
            }
        }

        sessionManager.onNavigationStateChange = { [weak self] in
            self?.updateNavButtons()
        }
        sessionManager.onStatusSummaryChange = { [weak self] in
            self?.refreshServerMenus()
            self?.refreshCrossServerIndicators()
        }
        sessionManager.onPageLoadSuccess = { [weak self] ep in
            guard let self = self, ep.id == self.store.selectedServer.id else { return }
            self.hideOverlay()
            self.updateStatusBanner()
        }
        sessionManager.onPageLoadError = { [weak self] ep, message in
            guard let self = self, ep.id == self.store.selectedServer.id else { return }
            self.showOverlay(
                title: "无法连接到 \(ep.name)",
                detail: "\(ep.urlString)\n\(message)",
                spinning: false,
                showLogs: ep.isBuiltinLocal
            )
            self.updateStatusBanner()
        }

        supervisor.startMonitoring()
        sessionManager.prewarmServers(store.servers, localBackendReady: supervisor.state.isReady)
        refreshServerMenus()
        activateSelectedServer()
        refreshCrossServerIndicators()
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationDidBecomeActive(_ notification: Notification) {
        sessionManager.syncForegroundVisibilityFlags()
        refreshServerMenus()
        refreshCrossServerIndicators()
    }

    func applicationDidResignActive(_ notification: Notification) {
        sessionManager.syncForegroundVisibilityFlags()
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        showMainWindow()
        return true
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        false
    }

    func applicationWillTerminate(_ notification: Notification) {
        supervisor.stopEmbeddedIfOwned()
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        sender.orderOut(nil)
        sessionManager.syncForegroundVisibilityFlags()
        return false
    }

    func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        willPresent notification: UNNotification,
        withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void
    ) {
        completionHandler([.banner, .sound])
    }

    func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        didReceive response: UNNotificationResponse,
        withCompletionHandler completionHandler: @escaping () -> Void
    ) {
        let targetId = response.notification.request.content.userInfo["serverId"] as? String
        showMainWindow()
        if let targetId = targetId {
            store.select(id: targetId)
        }
        completionHandler()
    }

    // MARK: - Window & Overlay

    private func setupMainWindow() {
        let rect = NSRect(x: 0, y: 0, width: 1320, height: 860)
        window = NSWindow(
            contentRect: rect,
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        window.title = "Team Bot"
        window.minSize = NSSize(width: 860, height: 560)
        window.toolbarStyle = .unified
        window.delegate = self
        window.center()
        window.setFrameAutosaveName("TeamBotMainWindow")

        let toolbar = NSToolbar(identifier: "TeamBotToolbarV3")
        toolbar.delegate = self
        toolbar.displayMode = .iconOnly
        window.toolbar = toolbar

        let root = NSView(frame: rect)
        sessionManager.containerView.translatesAutoresizingMaskIntoConstraints = false
        root.addSubview(sessionManager.containerView)

        buildOverlayView(in: root)

        NSLayoutConstraint.activate([
            sessionManager.containerView.leadingAnchor.constraint(equalTo: root.leadingAnchor),
            sessionManager.containerView.trailingAnchor.constraint(equalTo: root.trailingAnchor),
            sessionManager.containerView.topAnchor.constraint(equalTo: root.topAnchor),
            sessionManager.containerView.bottomAnchor.constraint(equalTo: root.bottomAnchor),
        ])

        window.contentView = root
        window.makeKeyAndOrderFront(nil)
    }

    private func buildOverlayView(in root: NSView) {
        let effect = NSVisualEffectView()
        effect.material = .windowBackground
        effect.blendingMode = .withinWindow
        effect.state = .active
        effect.translatesAutoresizingMaskIntoConstraints = false
        effect.isHidden = true

        overlaySpinner = NSProgressIndicator()
        overlaySpinner.style = .spinning
        overlaySpinner.controlSize = .regular
        overlaySpinner.translatesAutoresizingMaskIntoConstraints = false

        overlayTitleField = NSTextField(labelWithString: "正在启动 Team Bot…")
        overlayTitleField.font = NSFont.systemFont(ofSize: 16, weight: .semibold)
        overlayTitleField.alignment = .center

        overlayDetailField = NSTextField(wrappingLabelWithString: "")
        overlayDetailField.font = NSFont.systemFont(ofSize: 13)
        overlayDetailField.textColor = .secondaryLabelColor
        overlayDetailField.alignment = .center
        overlayDetailField.maximumNumberOfLines = 4

        retryButton = NSButton(title: "重试连接", target: self, action: #selector(retryConnectionAction))
        retryButton.bezelStyle = .rounded

        logsButton = NSButton(title: "查看后台日志", target: self, action: #selector(openLogsAction))
        logsButton.bezelStyle = .rounded

        let btnRow = NSStackView(views: [retryButton, logsButton])
        btnRow.orientation = .horizontal
        btnRow.spacing = 12

        let stack = NSStackView(views: [overlaySpinner, overlayTitleField, overlayDetailField, btnRow])
        stack.orientation = .vertical
        stack.alignment = .centerX
        stack.spacing = 14
        stack.translatesAutoresizingMaskIntoConstraints = false

        effect.addSubview(stack)
        root.addSubview(effect)

        NSLayoutConstraint.activate([
            effect.leadingAnchor.constraint(equalTo: root.leadingAnchor),
            effect.trailingAnchor.constraint(equalTo: root.trailingAnchor),
            effect.topAnchor.constraint(equalTo: root.topAnchor),
            effect.bottomAnchor.constraint(equalTo: root.bottomAnchor),

            stack.centerXAnchor.constraint(equalTo: effect.centerXAnchor),
            stack.centerYAnchor.constraint(equalTo: effect.centerYAnchor),
            stack.widthAnchor.constraint(lessThanOrEqualToConstant: 460),
        ])
        overlayView = effect
    }

    private func showOverlay(title: String, detail: String, spinning: Bool, showLogs: Bool) {
        overlayTitleField.stringValue = title
        overlayDetailField.stringValue = detail
        if spinning {
            overlaySpinner.isHidden = false
            overlaySpinner.startAnimation(nil)
            retryButton.isHidden = true
        } else {
            overlaySpinner.stopAnimation(nil)
            overlaySpinner.isHidden = true
            retryButton.isHidden = false
        }
        logsButton.isHidden = !showLogs
        overlayView.isHidden = false
    }

    private func hideOverlay() {
        overlaySpinner.stopAnimation(nil)
        overlayView.isHidden = true
    }

    // MARK: - Server Activation & Cross-Server Status

    private func activateSelectedServer() {
        let ep = store.selectedServer
        window.title = "Team Bot — \(ep.name)"
        updateStatusBanner()

        if ep.isBuiltinLocal {
            if supervisor.state.isReady {
                hideOverlay()
                sessionManager.showServer(ep)
            } else {
                showOverlay(
                    title: "正在连接本机 Team Bot 服务…",
                    detail: "自动探测运行中的本机服务，未运行时将启动内置后台（127.0.0.1:\(supervisor.activePort)）",
                    spinning: true,
                    showLogs: true
                )
                supervisor.ensureLocalBackendReady { [weak self] ok in
                    guard let self = self else { return }
                    self.refreshServerMenus()
                    if ok {
                        self.sessionManager.prewarmServers(self.store.servers, localBackendReady: true)
                    }
                    let currentEp = self.store.selectedServer
                    guard currentEp.id == ep.id else { return }
                    if ok {
                        self.hideOverlay()
                        self.sessionManager.showServer(currentEp)
                    } else {
                        let reason: String
                        if case .failed(let r) = self.supervisor.state {
                            reason = r
                        } else {
                            reason = "无法连接 \(self.supervisor.baseURLString)"
                        }
                        self.showOverlay(
                            title: "本机服务启动失败",
                            detail: reason,
                            spinning: false,
                            showLogs: true
                        )
                    }
                }
            }
        } else {
            hideOverlay()
            sessionManager.showServer(ep)
        }
    }

    private static func makeInlineBadgeImage(unread: Int, busy: Int, warning: Bool = false) -> NSImage? {
        if warning {
            let size = NSSize(width: 10, height: 16)
            let img = NSImage(size: size, flipped: false) { _ in
                NSColor.systemOrange.setFill()
                NSBezierPath(ovalIn: NSRect(x: 1, y: 4, width: 8, height: 8)).fill()
                return true
            }
            img.isTemplate = false
            return img
        }
        if unread > 0 {
            let txt = unread > 99 ? "99+" : "\(unread)"
            let font = NSFont.systemFont(ofSize: 10.5, weight: .bold)
            let attrs: [NSAttributedString.Key: Any] = [
                .font: font,
                .foregroundColor: NSColor.white,
            ]
            let attrStr = NSAttributedString(string: txt, attributes: attrs)
            let textSize = attrStr.size()
            let pillHeight: CGFloat = 16.0
            let pillWidth = max(pillHeight, ceil(textSize.width) + 8.0)
            let size = NSSize(width: pillWidth + 2.0, height: pillHeight)
            let img = NSImage(size: size, flipped: false) { _ in
                let pillRect = NSRect(x: 1.0, y: 0.0, width: pillWidth, height: pillHeight)
                NSColor(srgbRed: 1.0, green: 0.23, blue: 0.19, alpha: 1.0).setFill()
                NSBezierPath(roundedRect: pillRect, xRadius: pillHeight / 2, yRadius: pillHeight / 2).fill()
                let tx = pillRect.midX - textSize.width / 2
                let ty = pillRect.midY - textSize.height / 2
                attrStr.draw(at: NSPoint(x: tx, y: ty))
                return true
            }
            img.isTemplate = false
            return img
        }
        if busy > 0 {
            let size = NSSize(width: 10, height: 16)
            let img = NSImage(size: size, flipped: false) { _ in
                NSColor(srgbRed: 0.19, green: 0.82, blue: 0.35, alpha: 1.0).setFill()
                NSBezierPath(ovalIn: NSRect(x: 1, y: 4, width: 8, height: 8)).fill()
                return true
            }
            img.isTemplate = false
            return img
        }
        return nil
    }

    private func configureServerMenuItem(_ mi: NSMenuItem, for ep: ServerEndpoint, isSelected: Bool) {
        mi.title = ep.displayTitle
        if !isSelected {
            let st = sessionManager.status(for: ep.id)
            mi.image = Self.makeInlineBadgeImage(unread: st.effectiveUnread, busy: st.busyCount)
        } else {
            mi.image = nil
        }
    }

    private func refreshCrossServerIndicators() {
        let currentServerUnread = sessionManager.activeServerUnread
        let currentServerBusy = sessionManager.activeServerBusy
        updateStatusBarBadge(unread: currentServerUnread, busy: currentServerBusy)

        guard let btn = crossAlertButton else { return }
        let others = store.servers.filter { $0.id != store.selectedId }
        let unreadOthers = others.filter { sessionManager.status(for: $0.id).effectiveUnread > 0 }
        let busyOthers = others.filter { sessionManager.status(for: $0.id).busyCount > 0 }

        let setPillVisible: (Bool) -> Void = { [weak self] visible in
            btn.isHidden = !visible
            if #available(macOS 15.0, *) {
                self?.crossAlertToolbarItem?.isHidden = !visible
            }
            if visible {
                btn.sizeToFit()
            }
        }

        btn.contentTintColor = nil
        btn.imagePosition = .imageTrailing
        btn.imageHugsTitle = true

        if store.selectedServer.isBuiltinLocal, case .failed = supervisor.state {
            crossAlertTargetServerId = nil
            crossAlertRetriesLocal = true
            btn.title = " 本机服务异常 "
            btn.image = Self.makeInlineBadgeImage(unread: 0, busy: 0, warning: true)
            btn.toolTip = "\(supervisor.state.summaryText)（点击重连）"
            setPillVisible(true)
        } else if !unreadOthers.isEmpty {
            crossAlertRetriesLocal = false
            let sum = unreadOthers.reduce(0) { $0 + sessionManager.status(for: $1.id).effectiveUnread }
            let preferred = unreadOthers.first(where: { $0.id == sessionManager.lastAlertServerId }) ?? unreadOthers[0]
            crossAlertTargetServerId = preferred.id
            let label = unreadOthers.count == 1 ? preferred.name : "其他服务器"
            btn.title = " \(label) "
            btn.image = Self.makeInlineBadgeImage(unread: sum, busy: 0)
            btn.toolTip = "点击切换到「\(preferred.name)」查看 \(sum) 条新消息"
            setPillVisible(true)
        } else if !busyOthers.isEmpty {
            crossAlertRetriesLocal = false
            let preferred = busyOthers[0]
            crossAlertTargetServerId = preferred.id
            let label = busyOthers.count == 1 ? preferred.name : "\(busyOthers.count) 个服务器"
            btn.title = " \(label) "
            btn.image = Self.makeInlineBadgeImage(unread: 0, busy: 1)
            btn.toolTip = "「\(preferred.name)」后台会话运行中，点击切换查看"
            setPillVisible(true)
        } else {
            crossAlertRetriesLocal = false
            crossAlertTargetServerId = nil
            btn.image = nil
            setPillVisible(false)
        }
    }

    private func updateStatusBanner() {
        refreshCrossServerIndicators()
    }

    private func updateNavButtons() {
        guard let nav = navSegment else { return }
        let wv = sessionManager.activeWebView
        nav.setEnabled(wv?.canGoBack ?? false, forSegment: 0)
        nav.setEnabled(wv?.canGoForward ?? false, forSegment: 1)
    }

    // MARK: - Toolbar

    func toolbarDefaultItemIdentifiers(_ toolbar: NSToolbar) -> [NSToolbarItem.Identifier] {
        [.navControls, .reloadPage, .flexibleSpace, .crossServerAlert, .serverPicker, .openBrowser]
    }

    func toolbarAllowedItemIdentifiers(_ toolbar: NSToolbar) -> [NSToolbarItem.Identifier] {
        toolbarDefaultItemIdentifiers(toolbar)
    }

    func toolbar(_ toolbar: NSToolbar, itemForItemIdentifier itemIdentifier: NSToolbarItem.Identifier, willBeInsertedIntoToolbar flag: Bool) -> NSToolbarItem? {
        let item = NSToolbarItem(itemIdentifier: itemIdentifier)
        switch itemIdentifier {
        case .navControls:
            let seg = NSSegmentedControl(
                images: [
                    NSImage(systemSymbolName: "chevron.left", accessibilityDescription: "后退") ?? NSImage(),
                    NSImage(systemSymbolName: "chevron.right", accessibilityDescription: "前进") ?? NSImage(),
                ],
                trackingMode: .momentary,
                target: self,
                action: #selector(navSegmentAction(_:))
            )
            seg.segmentStyle = .separated
            navSegment = seg
            item.view = seg
            item.label = "导航"
        case .reloadPage:
            let btn = NSButton(
                image: NSImage(systemSymbolName: "arrow.clockwise", accessibilityDescription: "刷新") ?? NSImage(),
                target: self,
                action: #selector(reloadAction)
            )
            btn.bezelStyle = .texturedRounded
            btn.toolTip = "刷新当前页面 (⌘R)"
            item.view = btn
            item.label = "刷新"
        case .crossServerAlert:
            let btn = NSButton(title: "", target: self, action: #selector(jumpToAlertServerAction))
            btn.bezelStyle = .recessed
            btn.font = NSFont.systemFont(ofSize: 12, weight: .semibold)
            btn.isHidden = true
            crossAlertButton = btn
            crossAlertToolbarItem = item
            if #available(macOS 15.0, *) {
                item.isHidden = true
            }
            item.view = btn
            item.label = "跨服提醒"
        case .serverPicker:
            let popup = NSPopUpButton(frame: NSRect(x: 0, y: 0, width: 310, height: 28), pullsDown: false)
            popup.target = self
            popup.action = #selector(serverPopupChanged(_:))
            popup.toolTip = "一键切换本机或团队服务器 (⌘1~9)"
            serverPopup = popup
            item.view = popup
            item.label = "服务器"
        case .openBrowser:
            let btn = NSButton(
                image: NSImage(systemSymbolName: "safari", accessibilityDescription: "在浏览器中打开") ?? NSImage(),
                target: self,
                action: #selector(openInBrowserAction)
            )
            btn.bezelStyle = .texturedRounded
            btn.toolTip = "在默认浏览器中打开当前页面 (⇧⌘O)"
            item.view = btn
            item.label = "浏览器打开"
        default:
            return nil
        }
        return item
    }

    private func refreshServerMenus() {
        // 1. Toolbar popup
        if let popup = serverPopup {
            popup.removeAllItems()
            let menu = NSMenu()
            for ep in store.servers {
                let isSel = (ep.id == store.selectedId)
                let mi = NSMenuItem(title: ep.displayTitle, action: nil, keyEquivalent: "")
                configureServerMenuItem(mi, for: ep, isSelected: isSel)
                mi.representedObject = ep.id
                menu.addItem(mi)
            }
            menu.addItem(.separator())
            let addItem = NSMenuItem(title: "添加服务器…", action: nil, keyEquivalent: "")
            addItem.representedObject = "__add__"
            menu.addItem(addItem)

            if !store.selectedServer.isBuiltinLocal {
                let editItem = NSMenuItem(title: "编辑「\(store.selectedServer.name)」…", action: nil, keyEquivalent: "")
                editItem.representedObject = "__edit__:\(store.selectedServer.id)"
                menu.addItem(editItem)

                let removeItem = NSMenuItem(title: "移除「\(store.selectedServer.name)」", action: nil, keyEquivalent: "")
                removeItem.representedObject = "__remove_current__"
                menu.addItem(removeItem)
            } else {
                let customs = store.servers.filter { !$0.isBuiltinLocal }
                if !customs.isEmpty {
                    let subRoot = NSMenuItem(title: "编辑已添加服务器", action: nil, keyEquivalent: "")
                    let sub = NSMenu()
                    for custom in customs {
                        let item = NSMenuItem(title: "\(custom.name) (\(custom.urlString))", action: #selector(editServerFromSubmenu(_:)), keyEquivalent: "")
                        item.target = self
                        item.representedObject = custom.id
                        sub.addItem(item)
                    }
                    subRoot.submenu = sub
                    menu.addItem(subRoot)
                }
            }
            popup.menu = menu
            if let idx = store.servers.firstIndex(where: { $0.id == store.selectedId }) {
                popup.selectItem(at: idx)
            }
        }

        // 2. Main Menu "服务器"
        if let sMenu = serverMainMenu {
            sMenu.removeAllItems()
            for (idx, ep) in store.servers.enumerated() {
                let key = idx < 9 ? "\(idx + 1)" : ""
                let isSel = (ep.id == store.selectedId)
                let mi = NSMenuItem(
                    title: ep.displayTitle,
                    action: #selector(selectServerFromMenuItem(_:)),
                    keyEquivalent: key
                )
                configureServerMenuItem(mi, for: ep, isSelected: isSel)
                mi.keyEquivalentModifierMask = [.command]
                mi.target = self
                mi.representedObject = ep.id
                mi.state = isSel ? .on : .off
                sMenu.addItem(mi)
            }
            sMenu.addItem(.separator())
            let addMi = NSMenuItem(title: "添加服务器…", action: #selector(promptAddServerAction), keyEquivalent: "n")
            addMi.keyEquivalentModifierMask = [.command, .shift]
            addMi.target = self
            sMenu.addItem(addMi)

            if !store.selectedServer.isBuiltinLocal {
                let editMi = NSMenuItem(title: "编辑「\(store.selectedServer.name)」…", action: #selector(promptEditCurrentServerAction), keyEquivalent: "e")
                editMi.keyEquivalentModifierMask = [.command, .shift]
                editMi.target = self
                sMenu.addItem(editMi)

                let delMi = NSMenuItem(title: "移除「\(store.selectedServer.name)」", action: #selector(removeCurrentServerAction), keyEquivalent: "")
                delMi.target = self
                sMenu.addItem(delMi)
            }
        }
    }

    // MARK: - Menu Bar Status Item (Top-Right Red Count > Green Running Dot > Normal Logo)

    private enum MenuBarLogoStyle: Int {
        case botHead = 1
        case codeBubble = 2
        case sparkleChat = 3
        case hexCore = 4
    }

    private var menuBarLogoStyle: MenuBarLogoStyle {
        let raw = UserDefaults.standard.integer(forKey: "menubar_logo_style_v1")
        return MenuBarLogoStyle(rawValue: raw) ?? .botHead
    }

    private func setupStatusBarItem() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        if let button = statusItem.button {
            button.title = ""
            button.imagePosition = .imageOnly
            button.toolTip = "Team Bot"
        }
        statusMenu = NSMenu()
        statusMenu.delegate = self
        statusItem.menu = statusMenu
        updateStatusBarBadge(unread: 0, busy: 0)
    }

    private func updateStatusBarBadge(unread: Int, busy: Int) {
        guard let button = statusItem?.button else { return }
        button.title = ""
        button.imagePosition = .imageOnly

        let labelText: String? = unread > 0 ? (unread > 99 ? "99+" : "\(unread)") : nil
        let showGreenDot = (unread == 0 && busy > 0)
        let extraWidth: CGFloat
        if let txt = labelText {
            extraWidth = txt.count >= 3 ? 11 : (txt.count == 2 ? 7 : 4)
        } else if showGreenDot {
            extraWidth = 3
        } else {
            extraWidth = 0
        }
        let canvasSize = NSSize(width: 20 + extraWidth, height: 18)
        let style = menuBarLogoStyle

        let img = NSImage(size: canvasSize, flipped: false) { rect in
            let isDark = NSAppearance.currentDrawing().bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
            let fgColor = (unread == 0 && !showGreenDot)
                ? NSColor.black
                : (isDark ? NSColor.white : NSColor.black.withAlphaComponent(0.88))

            Self.drawMenuBarBaseLogo(style: style, color: fgColor)

            if let txt = labelText {
                let font = NSFont.systemFont(ofSize: 8.0, weight: .bold)
                let attrs: [NSAttributedString.Key: Any] = [
                    .font: font,
                    .foregroundColor: NSColor.white,
                ]
                let attrStr = NSAttributedString(string: txt, attributes: attrs)
                let textSize = attrStr.size()
                let badgeHeight: CGFloat = 11.0
                let badgeWidth = max(badgeHeight, ceil(textSize.width) + 5.0)
                let badgeRect = NSRect(
                    x: rect.width - badgeWidth - 0.5,
                    y: rect.height - badgeHeight - 0.5,
                    width: badgeWidth,
                    height: badgeHeight
                )

                NSGraphicsContext.current?.saveGraphicsState()
                NSGraphicsContext.current?.compositingOperation = .clear
                let cutout = NSBezierPath(
                    roundedRect: badgeRect.insetBy(dx: -1.1, dy: -1.1),
                    xRadius: (badgeHeight + 2.2) / 2,
                    yRadius: (badgeHeight + 2.2) / 2
                )
                cutout.fill()
                NSGraphicsContext.current?.restoreGraphicsState()

                NSColor(srgbRed: 1.0, green: 0.23, blue: 0.19, alpha: 1.0).setFill()
                let pill = NSBezierPath(
                    roundedRect: badgeRect,
                    xRadius: badgeHeight / 2,
                    yRadius: badgeHeight / 2
                )
                pill.fill()

                let tx = badgeRect.midX - textSize.width / 2
                let ty = badgeRect.midY - textSize.height / 2
                attrStr.draw(at: NSPoint(x: tx, y: ty))
            } else if showGreenDot {
                let dotSize: CGFloat = 6.5
                let dotRect = NSRect(
                    x: rect.width - dotSize - 1.0,
                    y: rect.height - dotSize - 1.0,
                    width: dotSize,
                    height: dotSize
                )

                NSGraphicsContext.current?.saveGraphicsState()
                NSGraphicsContext.current?.compositingOperation = .clear
                NSBezierPath(ovalIn: dotRect.insetBy(dx: -1.2, dy: -1.2)).fill()
                NSGraphicsContext.current?.restoreGraphicsState()

                NSColor(srgbRed: 0.19, green: 0.82, blue: 0.35, alpha: 1.0).setFill()
                NSBezierPath(ovalIn: dotRect).fill()
            }
            return true
        }
        img.isTemplate = (unread == 0 && !showGreenDot)
        button.image = img
    }

    private static func drawMenuBarBaseLogo(style: MenuBarLogoStyle, color: NSColor) {
        color.setFill()
        color.setStroke()

        switch style {
        case .botHead:
            // Rounded robot head + antenna + cutout eyes
            let head = NSBezierPath(roundedRect: NSRect(x: 2.0, y: 2.0, width: 14.0, height: 11.2), xRadius: 3.6, yRadius: 3.6)
            head.fill()
            let stem = NSBezierPath()
            stem.lineWidth = 1.5
            stem.lineCapStyle = .round
            stem.move(to: NSPoint(x: 9.0, y: 13.0))
            stem.line(to: NSPoint(x: 9.0, y: 15.2))
            stem.stroke()
            NSBezierPath(ovalIn: NSRect(x: 7.7, y: 14.8, width: 2.6, height: 2.6)).fill()
            // Ears
            NSBezierPath(roundedRect: NSRect(x: 0.6, y: 5.5, width: 1.4, height: 4.2), xRadius: 0.7, yRadius: 0.7).fill()
            NSBezierPath(roundedRect: NSRect(x: 16.0, y: 5.5, width: 1.4, height: 4.2), xRadius: 0.7, yRadius: 0.7).fill()
            // Cutout eyes
            NSGraphicsContext.current?.saveGraphicsState()
            NSGraphicsContext.current?.compositingOperation = .clear
            NSBezierPath(ovalIn: NSRect(x: 5.1, y: 6.2, width: 2.5, height: 2.8)).fill()
            NSBezierPath(ovalIn: NSRect(x: 10.4, y: 6.2, width: 2.5, height: 2.8)).fill()
            NSGraphicsContext.current?.restoreGraphicsState()

        case .codeBubble:
            // Speech bubble with cutout >_ prompt
            let bubble = NSBezierPath(roundedRect: NSRect(x: 1.5, y: 3.5, width: 15.0, height: 12.0), xRadius: 3.8, yRadius: 3.8)
            bubble.fill()
            let tail = NSBezierPath()
            tail.move(to: NSPoint(x: 4.5, y: 3.8))
            tail.line(to: NSPoint(x: 3.2, y: 1.2))
            tail.line(to: NSPoint(x: 7.4, y: 3.8))
            tail.close()
            tail.fill()

            NSGraphicsContext.current?.saveGraphicsState()
            NSGraphicsContext.current?.compositingOperation = .clear
            let chevron = NSBezierPath()
            chevron.lineWidth = 1.7
            chevron.lineCapStyle = .round
            chevron.lineJoinStyle = .round
            chevron.move(to: NSPoint(x: 5.0, y: 11.5))
            chevron.line(to: NSPoint(x: 7.6, y: 9.5))
            chevron.line(to: NSPoint(x: 5.0, y: 7.5))
            chevron.stroke()

            let underscore = NSBezierPath()
            underscore.lineWidth = 1.7
            underscore.lineCapStyle = .round
            underscore.move(to: NSPoint(x: 9.6, y: 7.5))
            underscore.line(to: NSPoint(x: 13.0, y: 7.5))
            underscore.stroke()
            NSGraphicsContext.current?.restoreGraphicsState()

        case .sparkleChat:
            // Chat bubble with 4-point AI star cutout
            let bubble = NSBezierPath(roundedRect: NSRect(x: 1.5, y: 3.5, width: 15.0, height: 12.0), xRadius: 4.2, yRadius: 4.2)
            bubble.fill()
            let tail = NSBezierPath()
            tail.move(to: NSPoint(x: 4.8, y: 3.8))
            tail.line(to: NSPoint(x: 3.3, y: 1.2))
            tail.line(to: NSPoint(x: 7.6, y: 3.8))
            tail.close()
            tail.fill()

            NSGraphicsContext.current?.saveGraphicsState()
            NSGraphicsContext.current?.compositingOperation = .clear
            let cx: CGFloat = 9.0, cy: CGFloat = 9.5, rOut: CGFloat = 4.2, rIn: CGFloat = 1.35
            let star = NSBezierPath()
            star.move(to: NSPoint(x: cx, y: cy + rOut))
            star.line(to: NSPoint(x: cx + rIn, y: cy + rIn))
            star.line(to: NSPoint(x: cx + rOut, y: cy))
            star.line(to: NSPoint(x: cx + rIn, y: cy - rIn))
            star.line(to: NSPoint(x: cx, y: cy - rOut))
            star.line(to: NSPoint(x: cx - rIn, y: cy - rIn))
            star.line(to: NSPoint(x: cx - rOut, y: cy))
            star.line(to: NSPoint(x: cx - rIn, y: cy + rIn))
            star.close()
            star.fill()
            NSGraphicsContext.current?.restoreGraphicsState()

        case .hexCore:
            // Geometric hexagon multi-agent hub with smiling visor cutout
            let cx: CGFloat = 9.0, cy: CGFloat = 9.0, r: CGFloat = 7.2
            let hex = NSBezierPath()
            for i in 0..<6 {
                let angle = CGFloat(i) * (.pi / 3.0) + (.pi / 6.0)
                let pt = NSPoint(x: cx + r * cos(angle), y: cy + r * sin(angle))
                if i == 0 { hex.move(to: pt) } else { hex.line(to: pt) }
            }
            hex.close()
            hex.lineJoinStyle = .round
            hex.fill()

            NSGraphicsContext.current?.saveGraphicsState()
            NSGraphicsContext.current?.compositingOperation = .clear
            NSBezierPath(roundedRect: NSRect(x: 4.8, y: 7.0, width: 8.4, height: 4.0), xRadius: 2.0, yRadius: 2.0).fill()
            NSGraphicsContext.current?.restoreGraphicsState()
            NSBezierPath(ovalIn: NSRect(x: 6.2, y: 8.1, width: 1.8, height: 1.8)).fill()
            NSBezierPath(ovalIn: NSRect(x: 10.0, y: 8.1, width: 1.8, height: 1.8)).fill()
        }
    }

    func menuNeedsUpdate(_ menu: NSMenu) {
        guard menu === statusMenu else { return }
        menu.removeAllItems()

        let showItem = NSMenuItem(title: "显示 Team Bot 主窗口", action: #selector(showMainWindow), keyEquivalent: "")
        showItem.target = self
        menu.addItem(showItem)
        menu.addItem(.separator())

        let header = NSMenuItem(title: "切换服务器", action: nil, keyEquivalent: "")
        header.isEnabled = false
        menu.addItem(header)

        for ep in store.servers {
            let isSel = (ep.id == store.selectedId)
            let mi = NSMenuItem(
                title: ep.displayTitle,
                action: #selector(selectServerFromMenuItem(_:)),
                keyEquivalent: ""
            )
            configureServerMenuItem(mi, for: ep, isSelected: false)
            mi.target = self
            mi.representedObject = ep.id
            mi.state = isSel ? .on : .off
            menu.addItem(mi)
        }

        let addItem = NSMenuItem(title: "添加服务器…", action: #selector(promptAddServerAction), keyEquivalent: "")
        addItem.target = self
        menu.addItem(addItem)

        if !store.selectedServer.isBuiltinLocal {
            let editItem = NSMenuItem(title: "编辑「\(store.selectedServer.name)」…", action: #selector(promptEditCurrentServerAction), keyEquivalent: "")
            editItem.target = self
            menu.addItem(editItem)
        }

        menu.addItem(.separator())
        let localStatus = NSMenuItem(title: supervisor.state.summaryText, action: nil, keyEquivalent: "")
        localStatus.isEnabled = false
        menu.addItem(localStatus)

        let restartItem = NSMenuItem(title: "重新检测 / 拉起本机服务", action: #selector(retryConnectionAction), keyEquivalent: "")
        restartItem.target = self
        menu.addItem(restartItem)

        let logsItem = NSMenuItem(title: "查看后台日志…", action: #selector(openLogsAction), keyEquivalent: "")
        logsItem.target = self
        menu.addItem(logsItem)

        let browserItem = NSMenuItem(title: "在浏览器中打开当前页", action: #selector(openInBrowserAction), keyEquivalent: "")
        browserItem.target = self
        menu.addItem(browserItem)

        let styleRoot = NSMenuItem(title: "菜单栏图标样式", action: nil, keyEquivalent: "")
        let styleSub = NSMenu()
        let styles: [(MenuBarLogoStyle, String)] = [
            (.botHead, "样式 1 · 机器人头像"),
            (.codeBubble, "样式 2 · 代码气泡 >_"),
            (.sparkleChat, "样式 3 · AI 星芒气泡"),
            (.hexCore, "样式 4 · 六边形核心"),
        ]
        let currentStyle = menuBarLogoStyle
        for (st, label) in styles {
            let item = NSMenuItem(title: label, action: #selector(selectMenuBarStyleAction(_:)), keyEquivalent: "")
            item.target = self
            item.tag = st.rawValue
            item.state = (st == currentStyle) ? .on : .off
            styleSub.addItem(item)
        }
        styleRoot.submenu = styleSub
        menu.addItem(styleRoot)

        menu.addItem(.separator())
        let quitItem = NSMenuItem(title: "退出 Team Bot", action: #selector(quitAppAction), keyEquivalent: "q")
        quitItem.target = self
        menu.addItem(quitItem)
    }

    // MARK: - Application Main Menu (Required for ⌘C/⌘V/⌘A/⌘Z inside WKWebView)

    private func setupMainMenu() {
        let mainMenu = NSMenu()

        // 1. App Menu
        let appMenuItem = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "关于 Team Bot", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "隐藏 Team Bot", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        let hideOthers = appMenu.addItem(withTitle: "隐藏其他", action: #selector(NSApplication.hideOtherApplications(_:)), keyEquivalent: "h")
        hideOthers.keyEquivalentModifierMask = [.command, .option]
        appMenu.addItem(withTitle: "全部显示", action: #selector(NSApplication.unhideAllApplications(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "退出 Team Bot", action: #selector(quitAppAction), keyEquivalent: "q")
        appMenuItem.submenu = appMenu
        mainMenu.addItem(appMenuItem)

        // 2. Edit Menu (responder chain for WebKit inputs)
        let editMenuItem = NSMenuItem()
        let editMenu = NSMenu(title: "编辑")
        editMenu.addItem(withTitle: "撤销", action: Selector(("undo:")), keyEquivalent: "z")
        let redo = editMenu.addItem(withTitle: "重做", action: Selector(("redo:")), keyEquivalent: "Z")
        redo.keyEquivalentModifierMask = [.command, .shift]
        editMenu.addItem(.separator())
        editMenu.addItem(withTitle: "剪切", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "拷贝", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "粘贴", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editMenuItem.submenu = editMenu
        mainMenu.addItem(editMenuItem)

        // 3. View Menu
        let viewMenuItem = NSMenuItem()
        let viewMenu = NSMenu(title: "视图")
        viewMenu.addItem(withTitle: "刷新页面", action: #selector(reloadAction), keyEquivalent: "r")
        viewMenu.addItem(withTitle: "后退", action: #selector(goBackAction), keyEquivalent: "[")
        viewMenu.addItem(withTitle: "前进", action: #selector(goForwardAction), keyEquivalent: "]")
        viewMenu.addItem(.separator())
        viewMenu.addItem(withTitle: "收起 / 展开左侧导航栏", action: #selector(toggleLeftSidebarAction), keyEquivalent: "\\")
        viewMenu.addItem(.separator())
        let openExt = viewMenu.addItem(withTitle: "在默认浏览器中打开", action: #selector(openInBrowserAction), keyEquivalent: "O")
        openExt.keyEquivalentModifierMask = [.command, .shift]
        viewMenuItem.submenu = viewMenu
        mainMenu.addItem(viewMenuItem)

        // 4. Server Menu
        let serverMenuItem = NSMenuItem()
        serverMainMenu = NSMenu(title: "服务器")
        serverMenuItem.submenu = serverMainMenu
        mainMenu.addItem(serverMenuItem)

        // 5. Window Menu
        let winMenuItem = NSMenuItem()
        let winMenu = NSMenu(title: "窗口")
        winMenu.addItem(withTitle: "最小化", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        winMenu.addItem(withTitle: "缩放", action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
        winMenu.addItem(withTitle: "隐藏窗口到后台", action: #selector(hideWindowAction), keyEquivalent: "w")
        winMenu.addItem(.separator())
        winMenu.addItem(withTitle: "显示主窗口", action: #selector(showMainWindow), keyEquivalent: "0")
        winMenuItem.submenu = winMenu
        mainMenu.addItem(winMenuItem)
        NSApp.windowsMenu = winMenu

        NSApp.mainMenu = mainMenu
    }

    // MARK: - Actions

    @objc private func jumpToAlertServerAction() {
        if crossAlertRetriesLocal {
            retryConnectionAction()
            return
        }
        guard let target = crossAlertTargetServerId else { return }
        store.select(id: target)
    }

    @objc private func selectMenuBarStyleAction(_ sender: NSMenuItem) {
        UserDefaults.standard.set(sender.tag, forKey: "menubar_logo_style_v1")
        refreshCrossServerIndicators()
    }

    @objc private func showMainWindow() {
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        sessionManager.syncForegroundVisibilityFlags()
        refreshServerMenus()
        refreshCrossServerIndicators()
    }

    @objc private func hideWindowAction() {
        window.orderOut(nil)
        sessionManager.syncForegroundVisibilityFlags()
    }

    @objc private func quitAppAction() {
        NSApp.terminate(nil)
    }

    @objc private func reloadAction() {
        let ep = store.selectedServer
        if ep.isBuiltinLocal && !supervisor.state.isReady {
            activateSelectedServer()
        } else {
            hideOverlay()
            sessionManager.reloadActive(endpoint: ep)
        }
    }

    @objc private func retryConnectionAction() {
        if store.selectedServer.isBuiltinLocal {
            supervisor.ensureLocalBackendReady { [weak self] _ in
                self?.activateSelectedServer()
                if let ep = self?.store.selectedServer {
                    self?.sessionManager.reloadActive(endpoint: ep)
                }
            }
        } else {
            reloadAction()
        }
    }

    @objc private func openLogsAction() {
        let dir = supervisor.logDirectoryURL
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        NSWorkspace.shared.open(dir)
    }

    @objc private func goBackAction() {
        sessionManager.activeWebView?.goBack()
    }

    @objc private func goForwardAction() {
        sessionManager.activeWebView?.goForward()
    }

    @objc private func toggleLeftSidebarAction() {
        sessionManager.activeWebView?.evaluateJavaScript(
            "window.__tbToggleNav && window.__tbToggleNav();",
            completionHandler: nil
        )
    }

    @objc private func navSegmentAction(_ sender: NSSegmentedControl) {
        if sender.selectedSegment == 0 {
            goBackAction()
        } else if sender.selectedSegment == 1 {
            goForwardAction()
        }
    }

    @objc private func openInBrowserAction() {
        if let url = sessionManager.activeWebView?.url ?? store.selectedServer.baseURL {
            NSWorkspace.shared.open(url)
        }
    }

    @objc private func serverPopupChanged(_ sender: NSPopUpButton) {
        guard let rep = sender.selectedItem?.representedObject as? String else { return }
        if rep == "__add__" {
            refreshServerMenus()
            promptAddServerAction()
        } else if rep.hasPrefix("__edit__:") {
            let targetId = String(rep.dropFirst("__edit__:".count))
            refreshServerMenus()
            if let ep = store.servers.first(where: { $0.id == targetId }) {
                promptEditServer(ep)
            }
        } else if rep == "__remove_current__" {
            refreshServerMenus()
            removeCurrentServerAction()
        } else {
            store.select(id: rep)
        }
    }

    @objc private func editServerFromSubmenu(_ sender: NSMenuItem) {
        refreshServerMenus()
        guard let targetId = sender.representedObject as? String,
              let ep = store.servers.first(where: { $0.id == targetId }) else { return }
        promptEditServer(ep)
    }

    @objc private func selectServerFromMenuItem(_ sender: NSMenuItem) {
        guard let id = sender.representedObject as? String else { return }
        showMainWindow()
        store.select(id: id)
    }

    @objc private func promptAddServerAction() {
        showMainWindow()
        let alert = NSAlert()
        alert.messageText = "添加 Team Bot 服务器"
        alert.informativeText = "输入团队或云端 Team Bot 服务的名称与访问地址（支持 http:// 与 https://）："
        alert.addButton(withTitle: "添加并连接")
        alert.addButton(withTitle: "取消")

        let container = NSView(frame: NSRect(x: 0, y: 0, width: 340, height: 108))

        let nameLabel = NSTextField(labelWithString: "名称")
        nameLabel.frame = NSRect(x: 0, y: 86, width: 340, height: 18)
        let nameInput = NSTextField(frame: NSRect(x: 0, y: 60, width: 340, height: 24))
        nameInput.placeholderString = "例如：团队服务器"

        let urlLabel = NSTextField(labelWithString: "地址")
        urlLabel.frame = NSRect(x: 0, y: 34, width: 340, height: 18)
        let urlInput = NSTextField(frame: NSRect(x: 0, y: 8, width: 340, height: 24))
        urlInput.placeholderString = "例如：http://192.168.1.10:8766"

        container.addSubview(nameLabel)
        container.addSubview(nameInput)
        container.addSubview(urlLabel)
        container.addSubview(urlInput)
        alert.accessoryView = container

        alert.beginSheetModal(for: window) { [weak self] resp in
            guard resp == .alertFirstButtonReturn, let self = self else { return }
            switch self.store.addServer(name: nameInput.stringValue, rawURL: urlInput.stringValue) {
            case .success:
                break
            case .failure(let err):
                let errAlert = NSAlert(error: err)
                errAlert.beginSheetModal(for: self.window, completionHandler: nil)
            }
        }
    }

    @objc private func promptEditCurrentServerAction() {
        let ep = store.selectedServer
        guard !ep.isBuiltinLocal else { return }
        promptEditServer(ep)
    }

    private func promptEditServer(_ ep: ServerEndpoint) {
        guard !ep.isBuiltinLocal else { return }
        showMainWindow()

        let alert = NSAlert()
        alert.messageText = "编辑服务器「\(ep.name)」"
        alert.informativeText = "可修改显示名称或服务器访问地址（修改地址后会自动重新加载连接）："
        alert.addButton(withTitle: "保存")
        alert.addButton(withTitle: "取消")

        let container = NSView(frame: NSRect(x: 0, y: 0, width: 340, height: 108))

        let nameLabel = NSTextField(labelWithString: "名称")
        nameLabel.frame = NSRect(x: 0, y: 86, width: 340, height: 18)
        let nameInput = NSTextField(frame: NSRect(x: 0, y: 60, width: 340, height: 24))
        nameInput.stringValue = ep.name
        nameInput.placeholderString = "例如：团队服务器"

        let urlLabel = NSTextField(labelWithString: "地址")
        urlLabel.frame = NSRect(x: 0, y: 34, width: 340, height: 18)
        let urlInput = NSTextField(frame: NSRect(x: 0, y: 8, width: 340, height: 24))
        urlInput.stringValue = ep.urlString
        urlInput.placeholderString = "例如：http://192.168.1.10:8766"

        container.addSubview(nameLabel)
        container.addSubview(nameInput)
        container.addSubview(urlLabel)
        container.addSubview(urlInput)
        alert.accessoryView = container

        alert.beginSheetModal(for: window) { [weak self] resp in
            guard resp == .alertFirstButtonReturn, let self = self else { return }
            switch self.store.updateServer(id: ep.id, name: nameInput.stringValue, rawURL: urlInput.stringValue) {
            case .success(let result):
                if result.urlChanged {
                    self.sessionManager.removeSession(id: ep.id)
                    if self.store.selectedId == ep.id {
                        self.activateSelectedServer()
                    } else {
                        self.sessionManager.prewarmServers(self.store.servers, localBackendReady: self.supervisor.state.isReady)
                    }
                }
            case .failure(let err):
                let errAlert = NSAlert(error: err)
                errAlert.beginSheetModal(for: self.window, completionHandler: nil)
            }
        }
    }

    @objc private func removeCurrentServerAction() {
        let ep = store.selectedServer
        guard !ep.isBuiltinLocal else { return }
        let alert = NSAlert()
        alert.messageText = "移除服务器「\(ep.name)」？"
        alert.informativeText = "这只会从客户端列表移除 \(ep.urlString)，不会影响远端服务器上的任何数据。"
        alert.addButton(withTitle: "移除")
        alert.addButton(withTitle: "取消")
        alert.beginSheetModal(for: window) { [weak self] resp in
            guard resp == .alertFirstButtonReturn, let self = self else { return }
            self.sessionManager.removeSession(id: ep.id)
            self.store.removeServer(id: ep.id)
        }
    }
}

@main
struct TeamBotDesktopMain {
    static func main() {
        let app = NSApplication.shared
        app.setActivationPolicy(.regular)
        let delegate = AppDelegate()
        app.delegate = delegate
        app.run()
    }
}
