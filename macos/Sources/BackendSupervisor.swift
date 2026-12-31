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

    let healthURL = URL(string: "http://127.0.0.1:8765/api/health")!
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

    private var embeddedProcess: Process?
    private var logFileHandle: FileHandle?
    private var isEnsuring = false
    private var resolvedShellPath: String?
    private var heartbeatTimer: Timer?

    private init() {}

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
        probeHealth(timeout: 1.2) { [weak self] healthy in
            guard let self = self else { return }
            if healthy {
                if let proc = self.embeddedProcess, proc.isRunning {
                    self.state = .runningEmbedded(pid: proc.processIdentifier)
                } else {
                    self.state = .runningExternal
                }
                DispatchQueue.main.async { completion?(true) }
                return
            }
            self.launchEmbeddedBackend(completion: completion)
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
        probeHealth(timeout: 1.5) { [weak self] healthy in
            guard let self = self else { return }
            if healthy {
                if let proc = self.embeddedProcess, proc.isRunning {
                    self.state = .runningEmbedded(pid: proc.processIdentifier)
                } else {
                    self.state = .runningExternal
                }
            } else if case .runningExternal = self.state {
                self.state = .failed("外部本机服务已停止")
            } else if case .runningEmbedded = self.state {
                self.state = .failed("内置服务意外退出")
            }
        }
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
        session.dataTask(with: request) { _, response, error in
            session.finishTasksAndInvalidate()
            if error == nil, let http = response as? HTTPURLResponse, (200..<300).contains(http.statusCode) {
                completion(true)
            } else {
                completion(false)
            }
        }.resume()
    }

    private func launchEmbeddedBackend(completion: ((Bool) -> Void)?) {
        if isEnsuring {
            return
        }
        isEnsuring = true
        state = .startingEmbedded

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            guard let self = self else { return }
            defer { self.isEnsuring = false }

            guard let launchSpec = self.resolveBackendExecutable() else {
                self.state = .failed("未找到内置 Python 运行时或 team-bot 命令")
                DispatchQueue.main.async { completion?(false) }
                return
            }

            let fm = FileManager.default
            try? fm.createDirectory(at: self.logDirectoryURL, withIntermediateDirectories: true)
            if !fm.fileExists(atPath: self.logFileURL.path) {
                fm.createFile(atPath: self.logFileURL.path, contents: nil)
            }
            let handle = try? FileHandle(forWritingTo: self.logFileURL)
            _ = try? handle?.seekToEnd()
            self.logFileHandle = handle

            let proc = Process()
            proc.executableURL = launchSpec.executable
            proc.arguments = launchSpec.arguments
            proc.currentDirectoryURL = fm.homeDirectoryForCurrentUser

            var env = ProcessInfo.processInfo.environment
            let home = fm.homeDirectoryForCurrentUser.path
            env["HOME"] = home
            env["LANG"] = env["LANG"] ?? "en_US.UTF-8"
            env["PYTHONUNBUFFERED"] = "1"
            env["PATH"] = self.buildRichPath(home: home)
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
                self.embeddedProcess = proc
            } catch {
                self.state = .failed("启动失败：\(error.localizedDescription)")
                DispatchQueue.main.async { completion?(false) }
                return
            }

            let deadline = Date().addingTimeInterval(35.0)
            var ready = false
            while Date() < deadline {
                if !proc.isRunning {
                    break
                }
                let sem = DispatchSemaphore(value: 0)
                var ok = false
                self.probeHealth(timeout: 1.0) { healthy in
                    ok = healthy
                    sem.signal()
                }
                _ = sem.wait(timeout: .now() + 1.5)
                if ok {
                    ready = true
                    break
                }
                Thread.sleep(forTimeInterval: 0.4)
            }

            if ready {
                self.state = .runningEmbedded(pid: proc.processIdentifier)
                DispatchQueue.main.async { completion?(true) }
            } else {
                let code = proc.isRunning ? "启动超时" : "退出码 \(proc.terminationStatus)"
                self.state = .failed("本机后台未能就绪（\(code)），可点击查看日志")
                DispatchQueue.main.async { completion?(false) }
            }
        }
    }

    private func resolveBackendExecutable() -> (executable: URL, arguments: [String], extraEnv: [String: String])? {
        let fm = FileManager.default
        if let resURL = Bundle.main.resourceURL {
            let bundledPython = resURL.appendingPathComponent("python/bin/python3")
            let bundledWebDist = resURL.appendingPathComponent("web_dist")
            if fm.isExecutableFile(atPath: bundledPython.path) {
                var extra: [String: String] = [
                    "TEAM_BOT_HOST": "127.0.0.1",
                    "TEAM_BOT_PORT": "8765",
                ]
                if fm.fileExists(atPath: bundledWebDist.appendingPathComponent("index.html").path) {
                    extra["TEAM_BOT_WEB_DIST"] = bundledWebDist.path
                }
                return (
                    executable: bundledPython,
                    arguments: ["-m", "team_bot.cli", "start", "--host", "127.0.0.1", "--port", "8765", "--no-build"],
                    extraEnv: extra
                )
            }
        }

        let localBin = fm.homeDirectoryForCurrentUser.appendingPathComponent(".local/bin/team-bot")
        if fm.isExecutableFile(atPath: localBin.path) {
            return (
                executable: localBin,
                arguments: ["start", "--host", "127.0.0.1", "--port", "8765", "--no-build"],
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
