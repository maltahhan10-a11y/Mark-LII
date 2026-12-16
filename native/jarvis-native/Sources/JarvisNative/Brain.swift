// Brain: Apple's on-device model through FoundationModels. Guided generation, so a
// reply is always a valid object of the schema asked for. macOS owns the model's memory.
import Foundation

#if canImport(FoundationModels)
import FoundationModels

@available(macOS 26.0, *)
final class Brain: Service, @unchecked Sendable {
    private let model = SystemLanguageModel(guardrails: .permissiveContentTransformations)
    private let lock = NSLock()
    private var ready: [String: LanguageModelSession] = [:]  // prewarmed, one per instructions

    func start() async throws {
        guard case .available = model.availability else { throw Failure("Apple Intelligence is not available: \(model.availability)") }
    }

    /// A fresh session for these instructions, prewarmed if one was waiting; another is warmed for next time.
    private func session(_ instructions: String) -> LanguageModelSession {
        lock.lock()
        let waiting = ready.removeValue(forKey: instructions)
        lock.unlock()
        return waiting ?? LanguageModelSession(model: model, instructions: instructions)
    }

    private func warmNext(_ instructions: String) {
        let s = LanguageModelSession(model: model, instructions: instructions)
        s.prewarm()
        lock.lock()
        if ready.count > 6 { ready.removeAll() }
        ready[instructions] = s
        lock.unlock()
    }

    private func schema(_ d: [String: Any], _ name: String) throws -> DynamicGenerationSchema {
        let note = d["description"] as? String
        if let any = d["anyOf"] as? [[String: Any]] {
            return DynamicGenerationSchema(
                name: name, description: note,
                anyOf: try any.enumerated().map { try schema($1, $1["title"] as? String ?? "\(name)\($0)") })
        }
        if let values = d["enum"] as? [String] {
            return DynamicGenerationSchema(name: name, description: note, anyOf: values)
        }
        switch d["type"] as? String ?? "string" {
        case "object":
            let props = d["properties"] as? [String: [String: Any]] ?? [:]
            let order = d["order"] as? [String] ?? props.keys.sorted()
            let required = Set(d["required"] as? [String] ?? [])
            return DynamicGenerationSchema(
                name: name, description: note,
                properties: try order.compactMap { k in
                    guard let p = props[k] else { return nil }
                    return .init(
                        name: k, description: p["description"] as? String, schema: try schema(p, "\(name)_\(k)"),
                        isOptional: !required.contains(k))
                })
        case "array":
            return DynamicGenerationSchema(
                arrayOf: try schema(d["items"] as? [String: Any] ?? [:], "\(name)_item"),
                maximumElements: d["maxItems"] as? Int)
        case "integer": return DynamicGenerationSchema(type: Int.self)
        case "number": return DynamicGenerationSchema(type: Double.self)
        case "boolean": return DynamicGenerationSchema(type: Bool.self)
        default: return DynamicGenerationSchema(type: String.self)
        }
    }

    func handle(_ f: Frame, reply: Connection) async {
        let id = f.head["id"] ?? 0
        let instructions = f.head["instructions"] as? String ?? ""
        let prompt = f.head["prompt"] as? String ?? ""
        let options = GenerationOptions(
            samplingMode: (f.head["greedy"] as? Bool ?? true) ? .greedy : nil,
            maximumResponseTokens: f.head["max_tokens"] as? Int)
        let t = now()
        do {
            switch f.head["op"] as? String {
            case "pick":
                let root = try schema(f.head["schema"] as? [String: Any] ?? [:], "Answer")
                let g = try GenerationSchema(root: root, dependencies: [])
                let r = try await session(instructions).respond(
                    to: prompt, schema: g, includeSchemaInPrompt: f.head["show_schema"] as? Bool ?? true, options: options)
                reply.send(["id": id, "json": r.content.jsonString, "ms": ms(since: t)])
                warmNext(instructions)
            case "say":
                var sent = ""
                var first = 0.0
                for try await part in session(instructions).streamResponse(to: prompt, options: options) {
                    if first == 0 { first = ms(since: t) }
                    let full = part.content
                    // A caller that hung up has been interrupted: stop generating.
                    if full != sent, !reply.send(["id": id, "text": full, "ms": ms(since: t)]) { return }
                    sent = full
                }
                reply.send(["id": id, "done": true, "text": sent, "first_ms": first, "ms": ms(since: t)])
                warmNext(instructions)
            case "warm":
                warmNext(instructions)
                reply.send(["id": id, "ok": true])
            case "health":
                reply.send(["id": id, "ok": true, "model": "apple-on-device", "mb": footprintMB(), "context": model.contextSize])
            default:
                reply.send(["id": id, "error": "unknown op"])
            }
        } catch {
            reply.send(["id": id, "done": true, "error": "\(error)".prefix(400).description, "ms": ms(since: t)])
        }
    }
}
#endif
