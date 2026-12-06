import CryptoKit
import Foundation
import Security

// The link to JARVIS on the Mac: the same pairing as the phone app (a one-time
// key, approved at the Mac with Touch ID), then a device token kept in the
// Keychain and swapped for short-lived access tokens. The Mac's self-signed
// certificate is pinned the first time it's seen -- while pairing only -- and
// nothing else is ever trusted; a real Tailscale certificate just works.

enum Keychain {
    private static func base(_ key: String) -> [String: Any] {
        [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: "JarvisDrive", kSecAttrAccount as String: key]
    }
    static func get(_ key: String) -> String? {
        var q = base(key)
        q[kSecReturnData as String] = true
        var out: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let d = out as? Data else { return nil }
        return String(data: d, encoding: .utf8)
    }
    static func set(_ key: String, _ value: String?) {
        SecItemDelete(base(key) as CFDictionary)
        guard let value else { return }
        var add = base(key)
        add[kSecValueData as String] = Data(value.utf8)
        add[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly   // CarPlay runs with the phone locked
        SecItemAdd(add as CFDictionary, nil)
    }
}

struct CarState: Decodable {
    struct Timer: Decodable { let kind: String; let label: String; let remaining: Int; let paused: Bool }
    struct Agent: Decodable { let name: String; let role: String; let status: String; let step: String }
    struct Mission: Decodable { let title: String; let phase: String; let agents: [Agent] }
    struct Said: Decodable { let who: String; let text: String }
    let state: String
    let skin: String
    let timers: [Timer]
    let mission: Mission?
    let said: [Said]
    let route_id: Double?
}

struct Route: Codable {
    struct Step: Codable { let text: String; let m: Double; let s: Double; let at: [Double] }
    struct Place: Codable { let name: String?; let lat: Double?; let lon: Double? }
    let to: Place?
    let distance_m: Double
    let duration_s: Double
    let line: [[Double]]
    let steps: [Step]
}

struct Place: Decodable { let name: String; let address: String?; let lat: Double; let lon: Double }

enum LinkError: LocalizedError {
    case notPaired, refused(String)
    var errorDescription: String? {
        switch self {
        case .notPaired: "Pair with JARVIS on your Mac first."
        case .refused(let why): why
        }
    }
}

@MainActor final class JarvisLink: NSObject, ObservableObject {
    static let shared = JarvisLink()
    static let driving = "(Spoken from the car while driving: answer in one or two short spoken sentences, and don't use the screen, camera or gestures.) "

    @Published private(set) var host = UserDefaults.standard.string(forKey: "host") ?? ""
    @Published private(set) var paired = Keychain.get("device") != nil
    @Published var note = ""
    @Published private(set) var status = "offline"
    @Published private(set) var said: [CarState.Said] = []
    var onEvent: (([String: Any]) -> Void)?

    private var token: String?
    private var tokenAt = Date.distantPast
    private var events: URLSessionWebSocketTask?
    private var wantEvents = false
    nonisolated(unsafe) private var pinning = false
    private lazy var session = URLSession(configuration: .default, delegate: self, delegateQueue: nil)

    var urlSession: URLSession { session }

    // ── pairing ────────────────────────────────────────────────────────────
    func pair(host raw: String, key: String) async throws {
        var h = raw.trimmingCharacters(in: .whitespacesAndNewlines).trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        if !h.contains("://") { h = "https://" + h }
        if URL(string: h)?.port == nil { h += ":8000" }
        host = h
        UserDefaults.standard.set(h, forKey: "host")
        Keychain.set("pin", nil)                                  // a new pairing pins the Mac's certificate again
        pinning = true
        defer { pinning = false }
        let (_, r) = try await send("POST", "/api/pair", ["key": key.uppercased()], token: nil)
        guard let pid = r["pending"] as? String else { throw LinkError.refused(r["error"] as? String ?? "The Mac said no.") }
        note = "Approve this iPhone on your Mac…"
        for _ in 0..<120 {
            try await Task.sleep(for: .seconds(1))
            let (_, s) = try await send("GET", "/api/pair-status?id=\(pid)", nil, token: nil)
            switch s["state"] as? String {
            case "approved":
                Keychain.set("device", s["device_token"] as? String)
                token = s["token"] as? String
                tokenAt = .now
                paired = true
                note = "Paired with JARVIS."
                return
            case "pending": continue
            default: throw LinkError.refused("The Mac declined the pairing.")
            }
        }
        throw LinkError.refused("Nobody approved it on the Mac in time.")
    }

    func forget() {
        Keychain.set("device", nil); Keychain.set("pin", nil)
        token = nil; paired = false; stopEvents()
    }

    // ── requests ───────────────────────────────────────────────────────────
    func accessToken() async throws -> String {
        if let token, Date.now.timeIntervalSince(tokenAt) < 11 * 3600 { return token }
        guard let dev = Keychain.get("device") else { throw LinkError.notPaired }
        let (code, r) = try await send("POST", "/api/device-login", ["device_token": dev], token: nil)
        if code == 401 { forget(); throw LinkError.refused("This iPhone was unpaired on the Mac.") }
        guard let t = r["token"] as? String else { throw LinkError.refused("JARVIS isn't answering.") }
        token = t; tokenAt = .now
        return t
    }

    /// A JSON call with the access token; a token the Mac forgot (it restarted) is renewed once.
    func call<T: Decodable>(_ method: String, _ path: String, _ body: [String: Any]? = nil, as _: T.Type) async throws -> T {
        for attempt in 0..<2 {
            let tok = try await accessToken()
            let (code, data) = try await request(method, path, body, token: tok)
            if code == 401, attempt == 0 { token = nil; continue }
            guard (200..<300).contains(code) else { throw LinkError.refused("JARVIS answered \(code).") }
            return try JSONDecoder().decode(T.self, from: data)
        }
        throw LinkError.refused("JARVIS refused the request.")
    }

    func ask(_ text: String) async throws -> String {
        struct Reply: Decodable { let reply: String? }
        return try await call("POST", "/api/car/ask", ["text": text], as: Reply.self).reply ?? "No answer."
    }

    /// Something for JARVIS to do out loud (the car hears it on the voice link).
    func command(_ text: String) async throws {
        struct Ok: Decodable { let ok: Bool? }
        _ = try await call("POST", "/api/command", ["text": Self.driving + text], as: Ok.self)
    }

    func url(_ path: String, socket: Bool = false, token: String? = nil) -> URL? {
        var s = host + path
        if socket { s = s.replacingOccurrences(of: "https://", with: "wss://").replacingOccurrences(of: "http://", with: "ws://") }
        if let token { s += (s.contains("?") ? "&" : "?") + "token=" + (token.addingPercentEncoding(withAllowedCharacters: .alphanumerics) ?? "") }
        return URL(string: s)
    }

    private func request(_ method: String, _ path: String, _ body: [String: Any]?, token: String?) async throws -> (Int, Data) {
        guard let u = url(path) else { throw LinkError.notPaired }
        var rq = URLRequest(url: u, timeoutInterval: path.hasSuffix("/ask") ? 40 : 12)
        rq.httpMethod = method
        if let token { rq.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
        if let body {
            rq.setValue("application/json", forHTTPHeaderField: "Content-Type")
            rq.httpBody = try JSONSerialization.data(withJSONObject: body.compactMapValues { $0 is NSNull ? nil : $0 })
        }
        let (data, resp) = try await session.data(for: rq)
        return ((resp as? HTTPURLResponse)?.statusCode ?? 0, data)
    }

    private func send(_ method: String, _ path: String, _ body: [String: Any]?, token: String?) async throws -> (Int, [String: Any]) {
        let (code, data) = try await request(method, path, body, token: token)
        return (code, (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:])
    }

    // ── live status: the dashboard's event stream ──────────────────────────
    func listen() {
        guard !wantEvents else { return }
        wantEvents = true
        Task { await openEvents() }
    }

    func stopEvents() {
        wantEvents = false
        events?.cancel(with: .goingAway, reason: nil)
        events = nil
        status = "offline"
    }

    private func openEvents() async {
        while wantEvents {
            if let tok = try? await accessToken(), let u = url("/ws", socket: true, token: tok) {
                let t = session.webSocketTask(with: u)
                events = t
                t.resume()
                while wantEvents, let m = try? await t.receive() {
                    if case .string(let s) = m, let d = s.data(using: .utf8),
                       let msg = (try? JSONSerialization.jsonObject(with: d)) as? [String: Any] {
                        handle(msg)
                    }
                }
                token = nil                                       // it dropped: maybe the Mac restarted
            }
            status = "offline"
            onEvent?(["type": "status", "state": "offline"])
            try? await Task.sleep(for: .seconds(5))
        }
    }

    private func handle(_ msg: [String: Any]) {
        switch msg["type"] as? String {
        case "status": status = msg["state"] as? String ?? status
        case "log":
            if let text = msg["text"] as? String {
                said = Array((said + [CarState.Said(who: msg["speaker"] as? String ?? "", text: text)]).suffix(6))
            }
        default: break
        }
        if status == "offline" { status = "idle" }
        onEvent?(msg)
    }
}

extension JarvisLink: URLSessionDelegate {
    nonisolated func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge) async
        -> (URLSession.AuthChallengeDisposition, URLCredential?) {
        guard challenge.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust,
              let trust = challenge.protectionSpace.serverTrust else { return (.performDefaultHandling, nil) }
        if SecTrustEvaluateWithError(trust, nil) { return (.performDefaultHandling, nil) }        // a real certificate
        guard let leaf = (SecTrustCopyCertificateChain(trust) as? [SecCertificate])?.first else { return (.cancelAuthenticationChallenge, nil) }
        let print = SHA256.hash(data: SecCertificateCopyData(leaf) as Data).map { String(format: "%02x", $0) }.joined()
        if let pin = Keychain.get("pin") {
            return pin == print ? (.useCredential, URLCredential(trust: trust)) : (.cancelAuthenticationChallenge, nil)
        }
        guard pinning else { return (.cancelAuthenticationChallenge, nil) }
        Keychain.set("pin", print)                                // trust on first use, during pairing only
        return (.useCredential, URLCredential(trust: trust))
    }
}
