import Foundation

struct ServerEndpoint: Codable, Equatable {
    var id: String
    var name: String
    var urlString: String
    var isBuiltinLocal: Bool

    var baseURL: URL? {
        URL(string: urlString)
    }

    var displayTitle: String {
        if let host = baseURL?.host {
            let portPart = baseURL?.port.map { ":\($0)" } ?? ""
            return "\(name) (\(host)\(portPart))"
        }
        return name
    }

    static let builtinLocalId = "builtin-local"

    static func makeBuiltinLocal(port: Int = BackendSupervisor.defaultLocalPort) -> ServerEndpoint {
        ServerEndpoint(
            id: builtinLocalId,
            name: "本机服务",
            urlString: "http://127.0.0.1:\(port)",
            isBuiltinLocal: true
        )
    }

    static var builtinLocal: ServerEndpoint {
        makeBuiltinLocal(port: BackendSupervisor.shared.activePort)
    }
}

final class ServerStore {
    static let shared = ServerStore()

    private let serversKey = "saved_servers_v1"
    private let selectedIdKey = "selected_server_id_v1"
    private let defaults = UserDefaults.standard

    private(set) var servers: [ServerEndpoint] = []
    private(set) var selectedId: String = ServerEndpoint.builtinLocalId

    var onChange: (() -> Void)?

    private init() {
        load()
    }

    var selectedServer: ServerEndpoint {
        servers.first(where: { $0.id == selectedId }) ?? ServerEndpoint.builtinLocal
    }

    func load() {
        var loaded: [ServerEndpoint] = []
        if let data = defaults.data(forKey: serversKey),
           let decoded = try? JSONDecoder().decode([ServerEndpoint].self, from: data) {
            loaded = decoded.filter { !$0.isBuiltinLocal }
        }
        servers = [ServerEndpoint.builtinLocal] + loaded
        if let savedId = defaults.string(forKey: selectedIdKey),
           servers.contains(where: { $0.id == savedId }) {
            selectedId = savedId
        } else {
            selectedId = ServerEndpoint.builtinLocalId
        }
    }

    @discardableResult
    func updateBuiltinLocalPort(_ port: Int) -> Bool {
        let newURL = "http://127.0.0.1:\(port)"
        guard let idx = servers.firstIndex(where: { $0.isBuiltinLocal }) else { return false }
        guard servers[idx].urlString != newURL else { return false }
        servers[idx].urlString = newURL
        return true
    }

    func select(id: String) {
        guard servers.contains(where: { $0.id == id }) else { return }
        selectedId = id
        defaults.set(id, forKey: selectedIdKey)
        onChange?()
    }

    @discardableResult
    func addServer(name: String, rawURL: String) -> Result<ServerEndpoint, NSError> {
        let trimmedName = name.trimmingCharacters(in: .whitespacesAndNewlines)
        var trimmedURL = rawURL.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmedURL.isEmpty && !trimmedURL.contains("://") {
            trimmedURL = "http://" + trimmedURL
        }
        while trimmedURL.hasSuffix("/") {
            trimmedURL.removeLast()
        }
        guard let url = URL(string: trimmedURL),
              let scheme = url.scheme?.lowercased(),
              (scheme == "http" || scheme == "https"),
              let host = url.host, !host.isEmpty else {
            return .failure(NSError(
                domain: "TeamBot",
                code: 1,
                userInfo: [NSLocalizedDescriptionKey: "请输入有效的 http:// 或 https:// 服务器地址，例如 http://192.168.1.10:8766"]
            ))
        }
        let finalName = trimmedName.isEmpty ? host : trimmedName
        if let existing = servers.first(where: { $0.urlString.caseInsensitiveCompare(trimmedURL) == .orderedSame }) {
            select(id: existing.id)
            return .success(existing)
        }
        let endpoint = ServerEndpoint(
            id: UUID().uuidString,
            name: finalName,
            urlString: trimmedURL,
            isBuiltinLocal: false
        )
        servers.append(endpoint)
        saveCustomServers()
        select(id: endpoint.id)
        return .success(endpoint)
    }

    func updateServer(id: String, name: String, rawURL: String) -> Result<(endpoint: ServerEndpoint, urlChanged: Bool), NSError> {
        guard id != ServerEndpoint.builtinLocalId,
              let idx = servers.firstIndex(where: { $0.id == id }) else {
            return .failure(NSError(
                domain: "TeamBot",
                code: 2,
                userInfo: [NSLocalizedDescriptionKey: "内置本机服务由桌面端自动探测和托管，不可手动修改地址"]
            ))
        }
        let trimmedName = name.trimmingCharacters(in: .whitespacesAndNewlines)
        var trimmedURL = rawURL.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmedURL.isEmpty && !trimmedURL.contains("://") {
            trimmedURL = "http://" + trimmedURL
        }
        while trimmedURL.hasSuffix("/") {
            trimmedURL.removeLast()
        }
        guard let url = URL(string: trimmedURL),
              let scheme = url.scheme?.lowercased(),
              (scheme == "http" || scheme == "https"),
              let host = url.host, !host.isEmpty else {
            return .failure(NSError(
                domain: "TeamBot",
                code: 1,
                userInfo: [NSLocalizedDescriptionKey: "请输入有效的 http:// 或 https:// 服务器地址，例如 http://192.168.1.10:8766"]
            ))
        }
        if let conflict = servers.first(where: { $0.id != id && $0.urlString.caseInsensitiveCompare(trimmedURL) == .orderedSame }) {
            return .failure(NSError(
                domain: "TeamBot",
                code: 3,
                userInfo: [NSLocalizedDescriptionKey: "该地址已存在于「\(conflict.name)」中"]
            ))
        }
        let finalName = trimmedName.isEmpty ? host : trimmedName
        let urlChanged = (servers[idx].urlString != trimmedURL)
        servers[idx].name = finalName
        servers[idx].urlString = trimmedURL
        saveCustomServers()
        onChange?()
        return .success((servers[idx], urlChanged))
    }

    func removeServer(id: String) {
        guard id != ServerEndpoint.builtinLocalId else { return }
        servers.removeAll { $0.id == id }
        if selectedId == id {
            selectedId = ServerEndpoint.builtinLocalId
            defaults.set(selectedId, forKey: selectedIdKey)
        }
        saveCustomServers()
        onChange?()
    }

    private func saveCustomServers() {
        let custom = servers.filter { !$0.isBuiltinLocal }
        if let data = try? JSONEncoder().encode(custom) {
            defaults.set(data, forKey: serversKey)
        }
    }
}
