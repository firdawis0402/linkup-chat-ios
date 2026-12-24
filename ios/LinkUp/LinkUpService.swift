import Foundation

final class LinkUpService {
    private let key = "linkupServerUrl"

    func handle(action: String, payload: [String: Any]) -> [String: Any] {
        switch action {
        case "getServer":
            return success(["url": serverURL() ?? ""])
        case "setServer":
            guard let raw = payload["url"] as? String else { return failure("请输入服务器地址") }
            guard let clean = normalize(raw) else { return failure("请输入有效的 HTTP 或 HTTPS 服务器地址") }
            UserDefaults.standard.set(clean, forKey: key)
            return success(["url": clean])
        case "clearServer":
            UserDefaults.standard.removeObject(forKey: key)
            return success([:])
        default:
            return failure("不支持的操作")
        }
    }

    func serverURL() -> String? {
        guard let raw = UserDefaults.standard.string(forKey: key), let clean = normalize(raw) else { return nil }
        return clean
    }

    private func normalize(_ raw: String) -> String? {
        let value = raw.trimmingCharacters(in: .whitespacesAndNewlines).trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        guard let url = URL(string: value), let scheme = url.scheme?.lowercased(),
              ["http", "https"].contains(scheme), let host = url.host, !host.isEmpty else { return nil }
        return value
    }

    private func success(_ data: [String: Any]) -> [String: Any] { ["ok": true, "data": data] }
    private func failure(_ message: String) -> [String: Any] { ["ok": false, "error": message] }
}
