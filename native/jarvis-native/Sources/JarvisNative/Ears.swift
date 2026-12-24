// Ears: 16 kHz mono int16 in, text out. Parakeet on the Neural Engine, so the GPU stays free.
import FluidAudio
import Foundation

final class Ears: Service, @unchecked Sendable {
    private let version: AsrModelVersion
    private let name: String
    private var asr: AsrManager!
    private var loadMs = 0.0

    init(model: String) {
        name = model
        switch model {
        case "v3": version = .v3
        case "redux": version = .redux
        default: version = .ultra
        }
    }

    func start() async throws {
        let t = now()
        let models = try await AsrModels.downloadAndLoad(version: version)
        asr = AsrManager(config: .default, models: models)
        try await asr.loadModels(models)
        _ = try? await hear([Float](repeating: 0, count: 16_000))  // compile and warm the first pass
        loadMs = ms(since: t)
    }

    private func hear(_ x: [Float]) async throws -> ASRResult {
        var state = TdtDecoderState.make(decoderLayers: await asr.decoderLayerCount)
        // The encoder needs at least a second of sound.
        let padded = x.count < 16_000 ? x + [Float](repeating: 0, count: 16_000 - x.count) : x
        return try await asr.transcribe(padded, decoderState: &state)
    }

    func handle(_ f: Frame, reply: Connection) async {
        let id = f.head["id"] ?? 0
        switch f.head["op"] as? String {
        case "hear":
            let t = now()
            let x: [Float] = f.body.withUnsafeBytes { raw in
                raw.bindMemory(to: Int16.self).map { Float($0) / 32768 }
            }
            do {
                let r = try await hear(x)
                reply.send(["id": id, "text": r.text, "confidence": Double(r.confidence), "ms": ms(since: t)])
            } catch {
                reply.send(["id": id, "error": "\(error)"])
            }
        case "words":
            let words = f.head["words"] as? [String] ?? []
            let weight = (f.head["weight"] as? Double).map { Float($0) }
            await asr.setCustomVocabulary(words.map { CustomVocabularyTerm(text: $0, weight: weight) })
            reply.send(["id": id, "ok": true, "count": words.count])
        case "health":
            reply.send(["id": id, "ok": true, "model": name, "mb": footprintMB(), "load_ms": loadMs])
        default:
            reply.send(["id": id, "error": "unknown op"])
        }
    }
}
