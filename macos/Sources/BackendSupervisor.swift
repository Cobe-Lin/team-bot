import Cocoa
import Foundation

enum BackendState: Equatable {
    case checking
    case runningExternal
    case startingEmbedded
    case runningEmbedded(pid: Int32)
    case failed(String)

    var summaryText: String {
        switch self {
        case .checking:
            return "正在检测本机服务…"
        case .runningExternal:
            return "● 本机服务运行中（系统常驻）"
        case .startingEmbedded:
            return "⟳ 正在启动内置本机服务…"
        case .runningEmbedded(let pid):
            return "● 本机服务运行中（内置 PID \(pid)）"
        case .failed(let reason):
            return "⚠ 本机服务异常：\(reason)"
        }
    }

    var isReady: Bool {
        switch self {
        case .runningExternal, .runningEmbedded:
            return true
        default:
            return false
        }
    }
}

final class BackendSupervisor {
    static let shared = BackendSupervisor()
    static let defaultLocalPort = 8765

    private let stateLock = NSLock()
    private var _activePort: Int

    var activePort: Int {
        stateLock.lock()
        defer { stateLock.unlock() }
        return _activePort
    }

    var baseURLString: String {
        "http://127.0.0.1:\(activePort)"
    }

    var healthURL: URL {
        URL(string: "http://127.0.0.1:\(activePort)/api/health")!
    }

    let logDirectoryURL: URL = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent(".team-bot/logs", isDirectory: true)
    var logFileURL: URL {
        logDirectoryURL.appendingPathComponent("desktop-app.log")
    }

    private(set) var state: BackendState = .checking {
        didSet {
            if oldValue != state {
                DispatchQueue.main.async { [state, weak self] in
                    guard let self = self else { return }
                    self.onStateChange?(state)
                }
            }
        }
    }

    var onStateChange: ((BackendState) -> Void)?
    var onPortChange: ((Int) -> Void)?

    private var embeddedProcess: Process?
    private var logFileHandle: FileHandle?
    private var isEnsuring = false
    private var pendingCompletions: [(Bool) -> Void] = []
    private var resolvedShellPath: String?
    private var heartbeatTimer: Timer?

    private init() {
        _activePort = Self.discoverConfiguredPorts().first ?? Self.defaultLocalPort
    }

    private func setActivePort(_ port: Int) {
        stateLock.lock()
        let changed = (_activePort != port)
        _activePort = port
        stateLock.unlock()
        if changed {
            DispatchQueue.main.async { [weak self] in
                self?.onPortChange?(port)
            }
        }
    }

    private func candidateLocalPorts() -> [Int] {
        var ordered: [Int] = []
        let appendUnique: (Int) -> Void = { p in
            guard (1...65535).contains(p), !ordered.contains(p) else { return }
            ordered.append(p)
        }
        appendUnique(activePort)
        for p in Self.discoverConfiguredPorts() {
            appendUnique(p)
        }
        appendUnique(Self.defaultLocalPort)
        appendUnique(8766)
        return ordered
    }

    private static func discoverConfiguredPorts() -> [Int] {
        var ports: [Int] = []
        let addPort: (Int?) -> Void = { p in
            guard let p = p, (1...65535).contains(p), !ports.contains(p) else { return }
            ports.append(p)
        }

        // 1. Explicit environment variable
        if let raw = ProcessInfo.processInfo.environment["TEAM_BOT_PORT"]?.trimmingCharacters(in: .whitespacesAndNewlines) {
            addPort(Int(raw))
        }

        let fm = FileManager.default
        let home = fm.homeDirectoryForCurrentUser

        // 2. ~/.team-bot/.env (TEAM_BOT_PORT=...)
        let envFile = home.appendingPathComponent(".team-bot/.env")
        if let content = try? String(contentsOf: envFile, encoding: .utf8) {
            for line in content.components(separatedBy: .newlines) {
                let trimmed = line.trimmingCharacters(in: .whitespaces)
                guard !trimmed.isEmpty, !trimmed.hasPrefix("#") else { continue }
                let cleaned = trimmed.hasPrefix("export ") ? String(trimmed.dropFirst(7)).trimmingCharacters(in: .whitespaces) : trimmed
                if cleaned.hasPrefix("TEAM_BOT_PORT=") {
                    var val = String(cleaned.dropFirst("TEAM_BOT_PORT=".count))
                    if let hash = val.firstIndex(of: "#") {
                        val = String(val[..<hash])
                    }
                    val = val.trimmingCharacters(in: CharacterSet.whitespaces.union(CharacterSet(charactersIn: "\"'")))
                    addPort(Int(val))
                }
            }
        }

        // 3. ~/Library/LaunchAgents/*team-bot*.plist
        let launchAgents = home.appendingPathComponent("Library/LaunchAgents", isDirectory: true)
        if let files = try? fm.contentsOfDirectory(at: launchAgents, includingPropertiesForKeys: nil) {
            let matching = files
                .filter { url in
                    guard url.pathExtension.lowercased() == "plist" else { return false }
                    let lower = url.lastPathComponent.lowercased()
                    return lower.contains("team-bot") || lower.contains("team_bot")
                }
                .sorted { $0.lastPathComponent < $1.lastPathComponent }

            for plistURL in matching {
                guard let data = try? Data(contentsOf: plistURL),
                      let obj = try? PropertyListSerialization.propertyList(from: data, options: [], format: nil),
                      let dict = obj as? [String: Any] else { continue }
                if (dict["Disabled"] as? Bool) == true {
                    continue
                }
                let args = dict["ProgramArguments"] as? [String] ?? []
                let envVars = dict["EnvironmentVariables"] as? [String: Any] ?? [:]
                let runsTeamBot = args.contains { arg in
                    let lower = arg.lowercased()
                    return lower.contains("team-bot") || lower.contains("team_bot")
                }
                guard runsTeamBot else { continue }

                for (idx, arg) in args.enumerated() {
                    if (arg == "--port" || arg == "-p"), idx + 1 < args.count {
                        addPort(Int(args[idx + 1]))
                    } else if arg.hasPrefix("--port=") {
                        addPort(Int(String(arg.dropFirst("--port=".count))))
                    }
                }
                if let envPort = envVars["TEAM_BOT_PORT"] as? String {
                    addPort(Int(envPort.trimmingCharacters(in: .whitespacesAndNewlines)))
                } else if let envPortInt = envVars["TEAM_BOT_PORT"] as? Int {
                    addPort(envPortInt)
                }
            }
        }

        return ports
    }

    func startMonitoring() {
        ensureLocalBackendReady(completion: nil)
        DispatchQueue.main.async { [weak self] in
            guard let self = self else { return }
            self.heartbeatTimer?.invalidate()
            self.heartbeatTimer = Timer.scheduledTimer(withTimeInterval: 12.0, repeats: true) { [weak self] _ in
                self?.checkHealthQuietly()
            }
        }
    }

    func ensureLocalBackendReady(completion: ((Bool) -> Void)?) {
        stateLock.lock()
        if let completion = completion {
            pendingCompletions.append(completion)
        }
        if isEnsuring {
            stateLock.unlock()
            return
        }
        isEnsuring = true
        stateLock.unlock()

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            guard let self = self else { return }
            if let existingPort = self.findRunningLocalBackendSync(timeout: 1.0) {
                self.setActivePort(existingPort)
                if let proc = self.embeddedProcess, proc.isRunning {
                    self.state = .runningEmbedded(pid: proc.processIdentifier)
                } else {
                    self.state = .runningExternal
                }
                self.finishEnsuring(ok: true)
                return
            }
            self.launchEmbeddedBackendSync()
        }
    }

    private func finishEnsuring(ok: Bool) {
        stateLock.lock()
        isEnsuring = false
        let callbacks = pendingCompletions
        pendingCompletions.removeAll()
        stateLock.unlock()
        DispatchQueue.main.async {
            for cb in callbacks {
                cb(ok)
            }
        }
    }

    func restartEmbeddedBackend(completion: ((Bool) -> Void)? = nil) {
        stopEmbeddedIfOwned()
        DispatchQueue.global(qos: .userInitiated).asyncAfter(deadline: .now() + 0.5) { [weak self] in
            self?.ensureLocalBackendReady(completion: completion)
        }
    }

    func stopEmbeddedIfOwned() {
        heartbeatTimer?.invalidate()
        heartbeatTimer = nil
        guard let proc = embeddedProcess, proc.isRunning else {
            embeddedProcess = nil
            try? logFileHandle?.close()
            logFileHandle = nil
            return
        }
        proc.terminate()
        let deadline = Date().addingTimeInterval(3.0)
        while proc.isRunning && Date() < deadline {
            Thread.sleep(forTimeInterval: 0.1)
        }
        if proc.isRunning {
            kill(proc.processIdentifier, SIGKILL)
        }
        embeddedProcess = nil
        try? logFileHandle?.close()
        logFileHandle = nil
    }

    private func checkHealthQuietly() {
        stateLock.lock()
        let busy = isEnsuring
        stateLock.unlock()
        if busy { return }

        probeHealth(timeout: 1.5) { [weak self] healthy in
            guard let self = self else { return }
            if healthy {
                if let proc = self.embeddedProcess, proc.isRunning {
                    self.state = .runningEmbedded(pid: proc.processIdentifier)
                } else {
                    self.state = .runningExternal
                }
                return
            }

            if self.embeddedProcess == nil {
                DispatchQueue.global(qos: .utility).async { [weak self] in
                    guard let self = self else { return }
                    if let discovered = self.findRunningLocalBackendSync(timeout: 1.0) {
                        self.setActivePort(discovered)
                        self.state = .runningExternal
                    } else if case .runningExternal = self.state {
                        self.state = .failed("外部本机服务已停止")
                    }
                }
            } else if case .runningEmbedded = self.state {
                self.state = .failed("内置服务意外退出")
            }
        }
    }

    private func findRunningLocalBackendSync(timeout: TimeInterval) -> Int? {
        for port in candidateLocalPorts() {
            guard let url = URL(string: "http://127.0.0.1:\(port)/api/health") else { continue }
            if probeHealthSync(url: url, timeout: timeout) {
                return port
            }
        }
        return nil
    }

    private func probeHealthSync(url: URL, timeout: TimeInterval) -> Bool {
        let sem = DispatchSemaphore(value: 0)
        var ok = false
        probeHealth(url: url, timeout: timeout) { healthy in
            ok = healthy
            sem.signal()
        }
        _ = sem.wait(timeout: .now() + timeout + 0.5)
        return ok
    }

    func probeHealth(url: URL? = nil, timeout: TimeInterval = 1.5, completion: @escaping (Bool) -> Void) {
        let target = url ?? healthURL
        var request = URLRequest(url: target)
        request.timeoutInterval = timeout
        request.cachePolicy = .reloadIgnoringLocalAndRemoteCacheData
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = timeout
        config.timeoutIntervalForResource = timeout
        let session = URLSession(configuration: config)
        session.dataTask(with: request) { data, response, error in
            session.finishTasksAndInvalidate()
            guard error == nil,
                  let http = response as? HTTPURLResponse,
                  (200..<300).contains(http.statusCode),
                  let data = data,
                  let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  (obj["status"] as? String) == "ok",
                  obj["version"] is String else {
                completion(false)
                return
            }
            completion(true)
        }.resume()
    }

    private func launchEmbeddedBackendSync() {
        state = .startingEmbedded

        let port = activePort
        guard let launchSpec = resolveBackendExecutable(port: port) else {
            state = .failed("未找到内置 Python 运行时或 team-bot 命令")
            finishEnsuring(ok: false)
            return
        }

        let fm = FileManager.default
        try? fm.createDirectory(at: logDirectoryURL, withIntermediateDirectories: true)
        if !fm.fileExists(atPath: logFileURL.path) {
            fm.createFile(atPath: logFileURL.path, contents: nil)
        }
        let handle = try? FileHandle(forWritingTo: logFileURL)
        _ = try? handle?.seekToEnd()
        logFileHandle = handle

        let proc = Process()
        proc.executableURL = launchSpec.executable
        proc.arguments = launchSpec.arguments
        proc.currentDirectoryURL = fm.homeDirectoryForCurrentUser

        var env = ProcessInfo.processInfo.environment
        let home = fm.homeDirectoryForCurrentUser.path
        env["HOME"] = home
        env["LANG"] = env["LANG"] ?? "en_US.UTF-8"
        env["PYTHONUNBUFFERED"] = "1"
        env["PATH"] = buildRichPath(home: home)
        for (k, v) in launchSpec.extraEnv {
            env[k] = v
        }
        proc.environment = env
        if let handle = handle {
            proc.standardOutput = handle
            proc.standardError = handle
        }

        do {
            try proc.run()
            embeddedProcess = proc
        } catch {
            state = .failed("启动失败：\(error.localizedDescription)")
            finishEnsuring(ok: false)
            return
        }

        let targetHealth = URL(string: "http://127.0.0.1:\(port)/api/health")!
        let deadline = Date().addingTimeInterval(35.0)
        var ready = false
        while Date() < deadline {
            if !proc.isRunning {
                break
            }
            if probeHealthSync(url: targetHealth, timeout: 1.0) {
                ready = true
                break
            }
            Thread.sleep(forTimeInterval: 0.4)
        }

        if ready {
            state = .runningEmbedded(pid: proc.processIdentifier)
            finishEnsuring(ok: true)
        } else {
            let code = proc.isRunning ? "启动超时" : "退出码 \(proc.terminationStatus)"
            state = .failed("本机后台未能就绪（\(code)），可点击查看日志")
            finishEnsuring(ok: false)
        }
    }

    private func resolveBackendExecutable(port: Int) -> (executable: URL, arguments: [String], extraEnv: [String: String])? {
        let portStr = String(port)
        let fm = FileManager.default
        if let resURL = Bundle.main.resourceURL {
            let bundledPython = resURL.appendingPathComponent("python/bin/python3")
            let bundledWebDist = resURL.appendingPathComponent("web_dist")
            if fm.isExecutableFile(atPath: bundledPython.path) {
                var extra: [String: String] = [
                    "TEAM_BOT_HOST": "127.0.0.1",
                    "TEAM_BOT_PORT": portStr,
                ]
                if fm.fileExists(atPath: bundledWebDist.appendingPathComponent("index.html").path) {
                    extra["TEAM_BOT_WEB_DIST"] = bundledWebDist.path
                }
                return (
                    executable: bundledPython,
                    arguments: ["-m", "team_bot.cli", "start", "--host", "127.0.0.1", "--port", portStr, "--no-build"],
                    extraEnv: extra
                )
            }
        }

        let localBin = fm.homeDirectoryForCurrentUser.appendingPathComponent(".local/bin/team-bot")
        if fm.isExecutableFile(atPath: localBin.path) {
            return (
                executable: localBin,
                arguments: ["start", "--host", "127.0.0.1", "--port", portStr, "--no-build"],
                extraEnv: [:]
            )
        }
        return nil
    }

    private func buildRichPath(home: String) -> String {
        if let cached = resolvedShellPath {
            return cached
        }
        var parts: [String] = []
        if let shellExtracted = queryLoginShellPath() {
            parts.append(contentsOf: shellExtracted.split(separator: ":").map(String.init))
        }
        let standard = [
            "\(home)/.local/bin",
            "\(home)/.npm-global/bin",
            "\(home)/.antigravity/antigravity/bin",
            "\(home)/Library/Application Support/Antigravity/bin",
            "/opt/homebrew/bin",
            "/opt/homebrew/sbin",
            "/usr/local/bin",
            "/usr/bin",
            "/bin",
            "/usr/sbin",
            "/sbin",
            "/Library/Apple/usr/bin",
        ]
        for p in standard where !parts.contains(p) {
            parts.append(p)
        }
        let joined = parts.filter { !$0.isEmpty }.joined(separator: ":")
        resolvedShellPath = joined
        return joined
    }

    private func queryLoginShellPath() -> String? {
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/bin/zsh")
        proc.arguments = ["-ilc", "printf '__TB_PATH__%s__TB_END__' \"$PATH\""]
        let pipe = Pipe()
        proc.standardOutput = pipe
        proc.standardError = FileHandle.nullDevice
        do {
            try proc.run()
        } catch {
            return nil
        }
        let deadline = Date().addingTimeInterval(2.5)
        while proc.isRunning && Date() < deadline {
            Thread.sleep(forTimeInterval: 0.05)
        }
        if proc.isRunning {
            proc.terminate()
            return nil
        }
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        guard let text = String(data: data, encoding: .utf8),
              let start = text.range(of: "__TB_PATH__"),
              let end = text.range(of: "__TB_END__"),
              start.upperBound <= end.lowerBound else {
            return nil
        }
        return String(text[start.upperBound..<end.lowerBound])
    }
}
