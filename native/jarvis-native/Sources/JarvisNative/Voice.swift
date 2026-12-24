// Voice: text in, 24 kHz mono int16 out, a sentence at a time. Kokoro through Core ML.
import FluidAudio
import Foundation

final class Voice: Service, @unchecked Sendable {
    private let voice: String
    private var tts: KokoroAneManager!
    private var loadMs = 0.0

    init(voice: String) { self.voice = voice }

    func start() async throws {
        let t = now()
        tts = KokoroAneManager(defaultVoice: voice, version: .v3)
        try await tts.initialize(prewarm: [.stages])
        _ = try? await tts.synthesizeDetailed(text: "Ready.")
        loadMs = ms(since: t)
    }

    func handle(_ f: Frame, reply: Connection) async {
        let id = f.head["id"] ?? 0
        switch f.head["op"] as? String {
        case "say":
            let t = now()
            let text = f.head["text"] as? String ?? ""
            let who = f.head["voice"] as? String
            let speed = Float(f.head["speed"] as? Double ?? 1.0)
            do {
                var n = 0
                for try await part in tts.synthesizeStreaming(text: text, voice: who, speed: speed) {
                    var pcm = Data(capacity: part.samples.count * 2)
                    for s in part.samples {
                        var v = Int16(max(-1, min(1, s)) * 32767).littleEndian
                        withUnsafeBytes(of: &v) { pcm.append(contentsOf: $0) }
                    }
                    n += 1
                    // The caller hung up (interrupted): stop synthesising.
                    if !reply.send(["id": id, "part": n, "ms": ms(since: t), "rate": part.sampleRate], pcm) { return }
                }
                reply.send(["id": id, "done": true, "ms": ms(since: t)])
            } catch {
                reply.send(["id": id, "done": true, "error": "\(error)"])
            }
        case "lexicon":
            await tts.setEnglishCustomLexicon(f.head["entries"] as? [String: String] ?? [:])
            reply.send(["id": id, "ok": true])
        case "health":
            reply.send(["id": id, "ok": true, "model": "kokoro-82m", "voice": voice, "mb": footprintMB(), "load_ms": loadMs])
        default:
            reply.send(["id": id, "error": "unknown op"])
        }
    }
}
