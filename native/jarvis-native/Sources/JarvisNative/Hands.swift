// Hands: AppleScript without starting osascript each time. Scripts are compiled once
// and kept; a script is a handler `on go(a, b)` called with plain text arguments, so
// nothing the user says is ever pasted into code.
//
// Always a child of JARVIS, never a launchd service: macOS ties "may control Notes"
// to the app that started the process, and JARVIS already has that permission.
import Carbon
import Foundation

final class Hands: Service, @unchecked Sendable {
    private var compiled: [String: NSAppleScript] = [:]

    func start() async throws {}

    @MainActor
    private func run(_ source: String, _ args: [String]) throws -> String {
        let script: NSAppleScript
        if let known = compiled[source] {
            script = known
        } else {
            guard let s = NSAppleScript(source: source) else { throw Failure("could not read the script") }
            var err: NSDictionary?
            guard s.compileAndReturnError(&err) else { throw Failure(message(err)) }
            if compiled.count > 64 { compiled.removeAll() }
            compiled[source] = s
            script = s
        }
        let list = NSAppleEventDescriptor.list()
        for (i, a) in args.enumerated() { list.insert(NSAppleEventDescriptor(string: a), at: i + 1) }
        let call = NSAppleEventDescriptor(
            eventClass: AEEventClass(kASAppleScriptSuite), eventID: AEEventID(kASSubroutineEvent),
            targetDescriptor: nil, returnID: AEReturnID(kAutoGenerateReturnID), transactionID: AETransactionID(kAnyTransactionID))
        call.setDescriptor(NSAppleEventDescriptor(string: "go"), forKeyword: AEKeyword(keyASSubroutineName))
        call.setDescriptor(list, forKeyword: AEKeyword(keyDirectObject))
        var err: NSDictionary?
        let out = script.executeAppleEvent(call, error: &err)
        if let err { throw Failure(message(err)) }
        return text(out)
    }

    private func message(_ err: NSDictionary?) -> String {
        let n = err?[NSAppleScript.errorNumber] as? Int ?? 0
        return "\(err?[NSAppleScript.errorMessage] as? String ?? "the script failed") (\(n))"
    }

    /// Lists come back one item per line, nested lists tab separated: one trip for a whole table.
    private func text(_ d: NSAppleEventDescriptor, _ sep: String = "\n") -> String {
        guard d.descriptorType == typeAEList else { return d.stringValue ?? "" }
        guard d.numberOfItems > 0 else { return "" }
        return (1...d.numberOfItems).map { text(d.atIndex($0)!, "\t") }.joined(separator: sep)
    }

    func handle(_ f: Frame, reply: Connection) async {
        let id = f.head["id"] ?? 0
        let t = now()
        switch f.head["op"] as? String {
        case "script":
            do {
                let out = try await run(f.head["source"] as? String ?? "", f.head["args"] as? [String] ?? [])
                reply.send(["id": id, "ms": ms(since: t)], Data(out.utf8))
            } catch {
                reply.send(["id": id, "script_error": "\(error)", "ms": ms(since: t)])
            }
        case "health":
            reply.send(["id": id, "ok": true, "model": "AppleScript", "mb": footprintMB(), "kept": compiled.count])
        default:
            reply.send(["id": id, "error": "unknown op"])
        }
    }
}
