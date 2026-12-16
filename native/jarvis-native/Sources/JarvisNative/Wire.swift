// The wire: one frame is [u32 little-endian header length][JSON header][payload],
// where header["bytes"] is the payload length. Requests and replies look the same.
import Darwin
import Foundation

struct Frame {
    var head: [String: Any]
    var body = Data()
}

final class Connection: @unchecked Sendable {
    private let fd: Int32
    private let writeLock = NSLock()

    init(fd: Int32) {
        self.fd = fd
        var on: Int32 = 1
        setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &on, socklen_t(MemoryLayout<Int32>.size))
    }

    deinit { close(fd) }

    private func readExactly(_ n: Int) -> Data? {
        if n == 0 { return Data() }
        var out = Data(count: n)
        var got = 0
        while got < n {
            let r = out.withUnsafeMutableBytes { read(fd, $0.baseAddress! + got, n - got) }
            if r < 0 && errno == EINTR { continue }
            if r <= 0 { return nil }
            got += r
        }
        return out
    }

    func receive() -> Frame? {
        guard let lenBytes = readExactly(4) else { return nil }
        let len = lenBytes.withUnsafeBytes { Int($0.loadUnaligned(as: UInt32.self)) }
        guard len > 0, len < 4_000_000, let raw = readExactly(len),
            let head = (try? JSONSerialization.jsonObject(with: raw)) as? [String: Any]
        else { return nil }
        let n = head["bytes"] as? Int ?? 0
        guard n >= 0, n < 64_000_000, let body = readExactly(n) else { return nil }
        return Frame(head: head, body: body)
    }

    @discardableResult
    func send(_ head: [String: Any], _ body: Data = Data()) -> Bool {
        var h = head
        if !body.isEmpty { h["bytes"] = body.count }
        guard let raw = try? JSONSerialization.data(withJSONObject: h) else { return false }
        var out = Data()
        var len = UInt32(raw.count).littleEndian
        withUnsafeBytes(of: &len) { out.append(contentsOf: $0) }
        out.append(raw)
        out.append(body)
        writeLock.lock()
        defer { writeLock.unlock() }
        var sent = 0
        while sent < out.count {
            let r = out.withUnsafeBytes { write(fd, $0.baseAddress! + sent, out.count - sent) }
            if r < 0 && errno == EINTR { continue }
            if r <= 0 { return false }
            sent += r
        }
        return true
    }
}

protocol Service: Sendable {
    /// Load the models. Called once, before the socket opens.
    func start() async throws
    func handle(_ f: Frame, reply: Connection) async
}

/// Accept connections on a private Unix socket and answer each one in order.
func serve(_ service: Service, at path: String) throws {
    unlink(path)
    let s = socket(AF_UNIX, SOCK_STREAM, 0)
    guard s >= 0 else { throw Failure("socket: \(String(cString: strerror(errno)))") }
    var addr = sockaddr_un()
    addr.sun_family = sa_family_t(AF_UNIX)
    let bytes = Array(path.utf8)
    guard bytes.count < MemoryLayout.size(ofValue: addr.sun_path) else { throw Failure("socket path too long") }
    withUnsafeMutableBytes(of: &addr.sun_path) { $0.copyBytes(from: bytes) }
    let old = umask(0o077)  // owner only
    let ok = withUnsafePointer(to: &addr) {
        $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { bind(s, $0, socklen_t(MemoryLayout<sockaddr_un>.size)) }
    }
    umask(old)
    guard ok == 0, listen(s, 8) == 0 else { throw Failure("bind \(path): \(String(cString: strerror(errno)))") }
    while true {
        let c = accept(s, nil, nil)
        if c < 0 { continue }
        let conn = Connection(fd: c)
        Thread.detachNewThread {
            while let f = conn.receive() {
                let done = DispatchSemaphore(value: 0)
                Task(priority: .userInitiated) {
                    await service.handle(f, reply: conn)
                    done.signal()
                }
                done.wait()
            }
        }
    }
}

struct Failure: Error, CustomStringConvertible {
    let description: String
    init(_ d: String) { description = d }
}

func ms(since t: UInt64) -> Double {
    (Double(DispatchTime.now().uptimeNanoseconds - t) / 1e6 * 10).rounded() / 10
}

func now() -> UInt64 { DispatchTime.now().uptimeNanoseconds }

/// Physical footprint, the number Activity Monitor shows, in MB.
func footprintMB() -> Double {
    var info = rusage_info_v4()
    let r = withUnsafeMutablePointer(to: &info) {
        $0.withMemoryRebound(to: rusage_info_t?.self, capacity: 1) { proc_pid_rusage(getpid(), RUSAGE_INFO_V4, $0) }
    }
    return r == 0 ? (Double(info.ri_phys_footprint) / 1_048_576).rounded() : 0
}
