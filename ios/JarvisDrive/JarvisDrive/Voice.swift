import AVFoundation

// JARVIS's own voice in the car, over the phone app's two sockets: the car's
// microphone goes up as 16 kHz 16-bit PCM (/ws/phone-audio) and JARVIS's voice
// comes back as 24 kHz PCM (/ws/phone-speaker). Voice processing cancels the
// echo, so JARVIS doesn't hear itself through the car's speakers. The audio
// session is released as soon as the talk ends, as CarPlay asks.

@MainActor final class Voice: ObservableObject {
    static let shared = Voice()

    @Published private(set) var live = false
    private(set) var level: Float = 0                  // JARVIS's voice, 0...1, decays
    private(set) var lastSound = Date.distantPast      // the last time either side made a sound
    private(set) var lastJarvis = Date.distantPast
    var onLevel: ((Float) -> Void)?

    private let engine = AVAudioEngine()
    private let player = AVAudioPlayerNode()
    private let out = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 24000, channels: 1, interleaved: false)!
    private let up = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16000, channels: 1, interleaved: true)!
    private var mic: URLSessionWebSocketTask?
    private var speaker: URLSessionWebSocketTask?
    private var keepalive: Task<Void, Never>?

    func start() async throws {
        guard !live else { return }
        let link = JarvisLink.shared
        let tok = try await link.accessToken()
        guard let mu = link.url("/ws/phone-audio", socket: true, token: tok),
              let su = link.url("/ws/phone-speaker", socket: true, token: tok) else { throw LinkError.notPaired }

        let s = AVAudioSession.sharedInstance()
        try s.setCategory(.playAndRecord, mode: .default, options: [.allowBluetoothHFP, .defaultToSpeaker])
        try s.setActive(true)
        let input = engine.inputNode
        try input.setVoiceProcessingEnabled(true)
        if player.engine == nil { engine.attach(player) }
        engine.connect(player, to: engine.mainMixerNode, format: out)

        let hw = input.outputFormat(forBus: 0)
        guard let conv = AVAudioConverter(from: hw, to: up) else { throw LinkError.refused("The microphone format isn't supported.") }
        let upFormat = up
        input.installTap(onBus: 0, bufferSize: 1024, format: hw) { [weak self] buf, _ in
            let cap = AVAudioFrameCount(Double(buf.frameLength) * 16000 / hw.sampleRate + 32)
            guard let o = AVAudioPCMBuffer(pcmFormat: upFormat, frameCapacity: cap) else { return }
            var fed = false
            conv.convert(to: o, error: nil) { _, st in
                if fed { st.pointee = .noDataNow; return nil }
                fed = true; st.pointee = .haveData; return buf
            }
            let n = Int(o.frameLength)
            guard n > 0, let p = o.int16ChannelData?[0] else { return }
            var sum: Float = 0
            for i in 0..<n { let v = Float(p[i]) / 32768; sum += v * v }
            let data = Data(bytes: p, count: n * 2), rms = (sum / Float(n)).squareRoot()
            Task { @MainActor in self?.sendMic(data, rms) }
        }
        try engine.start()
        player.play()

        mic = link.urlSession.webSocketTask(with: mu)
        speaker = link.urlSession.webSocketTask(with: su)
        mic?.resume(); speaker?.resume()
        live = true
        lastSound = .now
        if let speaker { Task { await pump(speaker) } }
        keepalive = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(15))
                try? await self?.speaker?.send(.string("k"))
            }
        }
    }

    func stop() {
        guard live else { return }
        live = false
        keepalive?.cancel()
        engine.inputNode.removeTap(onBus: 0)
        player.stop()
        engine.stop()
        mic?.cancel(with: .goingAway, reason: nil); speaker?.cancel(with: .goingAway, reason: nil)
        mic = nil; speaker = nil
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
        level = 0
        onLevel?(0)
    }

    private func sendMic(_ data: Data, _ rms: Float) {
        guard live, let mic else { return }
        if rms > 0.03 { lastSound = .now }
        mic.send(.data(data)) { _ in }
    }

    private func pump(_ t: URLSessionWebSocketTask) async {
        while live, let m = try? await t.receive() {
            if case .data(let d) = m { play(d) }
        }
        if live { stop() }                                     // the Mac went away
    }

    private func play(_ d: Data) {
        let n = d.count / 2
        guard n > 0, let buf = AVAudioPCMBuffer(pcmFormat: out, frameCapacity: AVAudioFrameCount(n)), let f = buf.floatChannelData?[0] else { return }
        buf.frameLength = AVAudioFrameCount(n)
        var sum: Float = 0
        d.withUnsafeBytes { raw in
            let s = raw.bindMemory(to: Int16.self)
            for i in 0..<n { let v = Float(Int16(littleEndian: s[i])) / 32768; f[i] = v; sum += v * v }
        }
        player.scheduleBuffer(buf)
        level = min(1, (sum / Float(n)).squareRoot() * 4)
        lastSound = .now; lastJarvis = .now
        onLevel?(level)
    }
}
