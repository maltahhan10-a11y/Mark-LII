import AVFoundation
import CarPlay

// JARVIS on the car's screen. The base view is CarScreen (reactor + clock +
// weather, or the night map with turn-by-turn); over it sits CarPlay's map
// template with Talk / Map buttons and Agenda, Agents, Weather and Search.
// Talk opens JARVIS's own voice through the car's mic and speakers and closes
// itself after a few seconds of quiet, like Siri does.

@MainActor final class CarPlayScene: UIResponder, CPTemplateApplicationSceneDelegate, CPMapTemplateDelegate {
    var ic: CPInterfaceController?
    var window: CPWindow?
    let screen = CarScreen()
    let map = CPMapTemplate()
    var state: CarState?
    var mode = "reactor"
    var route: Route?
    private var routeId: Double?
    private var voiceTemplate: CPVoiceControlTemplate?
    private var loops: [Task<Void, Never>] = []
    private let speech = AVSpeechSynthesizer()
    private var connectedAt = Date()

    func templateApplicationScene(_ scene: CPTemplateApplicationScene, didConnect ic: CPInterfaceController, to window: CPWindow) {
        self.ic = ic
        self.window = window
        connectedAt = .now
        window.rootViewController = screen
        map.mapDelegate = self
        map.automaticallyHidesNavigationBar = false
        refreshButtons()
        ic.setRootTemplate(map, animated: false, completion: nil)
        wire()
        loops = [Task { await self.pollLoop() }, Task { await self.agendaLoop() }]
    }

    func templateApplicationScene(_ scene: CPTemplateApplicationScene, didDisconnect ic: CPInterfaceController, from window: CPWindow) {
        loops.forEach { $0.cancel() }
        loops = []
        endTalk()
        self.ic = nil
        self.window = nil
    }

    private func wire() {
        let link = JarvisLink.shared, glance = Glance.shared
        glance.start()
        link.listen()
        glance.onChange = { [weak self] in self?.pushGlance() }
        glance.onLocation = { [weak self] l in
            self?.screen.call("setLocation", ["lat": l.coordinate.latitude, "lon": l.coordinate.longitude, "heading": l.course, "speed": l.speed])
        }
        link.onEvent = { [weak self] msg in self?.event(msg) }
        Voice.shared.onLevel = { [weak self] v in self?.screen.call("setLevel", v) }
        screen.onMessage = { [weak self] m in self?.page(m) }
        screen.call("setState", link.status)
        pushGlance()
    }

    // ── what JARVIS and the page say ───────────────────────────────────────
    private func event(_ msg: [String: Any]) {
        switch msg["type"] as? String {
        case "status": screen.call("setState", msg["state"] as? String ?? "idle")
        case "log" where msg["speaker"] as? String == "jarvis": screen.call("caption", msg["text"] as? String ?? "")
        case "notify": screen.call("assemble", (msg["title"] as? String ?? msg["kind"] as? String ?? "JARVIS"))
        default: break
        }
    }

    private func page(_ m: [String: Any]) {
        switch m["type"] as? String {
        case "reroute":
            if let to = route?.to, let name = to.name { Task { await navigate(name, lat: to.lat, lon: to.lon) } }
        case "turn": speak(m["text"] as? String ?? "")
        case "arrived":
            guard route != nil else { return }
            speak("You have arrived.")
            endRoute()
            screen.call("assemble", "ARRIVED")
        default: break
        }
    }

    private func speak(_ text: String) {
        guard !text.isEmpty, !Voice.shared.live else { return }        // JARVIS talking wins over a turn prompt
        let u = AVSpeechUtterance(string: text)
        u.voice = AVSpeechSynthesisVoice(language: "en-GB")
        speech.speak(u)
    }

    // ── keeping the dash fresh ─────────────────────────────────────────────
    private func pollLoop() async {
        while !Task.isCancelled {
            var path = "/api/car/state"
            if let l = Glance.shared.location {
                path += String(format: "?lat=%.5f&lon=%.5f", l.coordinate.latitude, l.coordinate.longitude)
            }
            if let s = try? await JarvisLink.shared.call("GET", path, as: CarState.self) {
                state = s
                screen.call("setSkin", s.skin)
                screen.call("setState", s.state)
                if let id = s.route_id, id != routeId {
                    // JARVIS planned a route ("take me to ..."): show it, unless it's from before this drive
                    let fresh = routeId != nil || id > connectedAt.timeIntervalSince1970 - 600
                    routeId = id
                    if fresh { await loadLastRoute() }
                }
                pushGlance()
            }
            try? await Task.sleep(for: .seconds(8))
        }
    }

    private func agendaLoop() async {
        while !Task.isCancelled {
            await Glance.shared.refresh()
            try? await Task.sleep(for: .seconds(60))
        }
    }

    private func loadLastRoute() async {
        struct Last: Decodable { let ok: Bool; let route: Route? }
        if let r = try? await JarvisLink.shared.call("GET", "/api/car/route/last", as: Last.self).route { show(r) }
    }

    func pushGlance() {
        let g = Glance.shared
        var chips: [String] = []
        for t in state?.timers.prefix(2) ?? [] {
            chips.append("\(t.label.isEmpty ? t.kind : t.label) \(t.paused ? "paused" : String(format: "%d:%02d", t.remaining / 60, t.remaining % 60))")
        }
        if let m = state?.mission {
            let busy = m.agents.filter { $0.status == "working" }.count
            chips.append(m.phase == "done" ? "Mission done" : "\(busy) agent\(busy == 1 ? "" : "s") working")
        }
        if !g.reminders.isEmpty { chips.append("\(g.reminders.count) reminder\(g.reminders.count == 1 ? "" : "s")") }
        var d: [String: Any] = ["next": g.next ?? NSNull(), "chips": chips]
        if let w = g.weather { d["weather"] = ["temp": w.temp, "code": w.code, "hi": w.hi, "lo": w.lo, "rain": w.rain] }
        screen.call("setGlance", d)
    }

    // ── buttons ────────────────────────────────────────────────────────────
    func refreshButtons() {
        func button(_ symbol: String, _ act: @escaping () -> Void) -> CPMapButton {
            let b = CPMapButton { _ in act() }
            b.image = UIImage(systemName: symbol)
            return b
        }
        func bar(_ title: String? = nil, _ symbol: String? = nil, _ act: @escaping () -> Void) -> CPBarButton {
            if let symbol, let img = UIImage(systemName: symbol) { return CPBarButton(image: img) { _ in act() } }
            return CPBarButton(title: title ?? "") { _ in act() }
        }
        var buttons = [button("waveform.circle.fill") { [weak self] in self?.toggleTalk() },
                       button(mode == "map" ? "atom" : "map.fill") { [weak self] in self?.setMode(self?.mode == "map" ? "reactor" : "map") }]
        if mode == "map" {
            buttons += [button("plus.magnifyingglass") { [weak self] in self?.screen.call("zoom", 1) },
                        button("minus.magnifyingglass") { [weak self] in self?.screen.call("zoom", -1) }]
        }
        map.mapButtons = buttons
        map.leadingNavigationBarButtons = [bar("Agenda") { [weak self] in self?.showAgenda() },
                                           bar("Agents") { [weak self] in self?.showAgents() }]
        map.trailingNavigationBarButtons = [route == nil ? bar(nil, "cloud.sun.fill") { [weak self] in self?.showWeather() }
                                                         : bar("End") { [weak self] in self?.endRoute() },
                                            bar(nil, "magnifyingglass") { [weak self] in self?.showSearch() }]
    }

    func setMode(_ m: String) {
        mode = m
        screen.call("setMode", m)
        refreshButtons()
    }

    // ── talking to JARVIS ──────────────────────────────────────────────────
    func toggleTalk() { Voice.shared.live ? endTalk() : beginTalk() }

    /// Opens the voice link; `say` is sent to JARVIS as soon as the car can hear it.
    func beginTalk(say: String? = nil, hint: String? = nil) {
        Task {
            do { try await Voice.shared.start() } catch { alert(error.localizedDescription); return }
            if let say { try? await JarvisLink.shared.command(say) }
            if let hint { screen.call("caption", hint) }
            let states = [("listening", "Listening…", "waveform"), ("thinking", "Thinking…", "ellipsis"),
                          ("speaking", "JARVIS", "speaker.wave.3.fill")].map {
                CPVoiceControlState(identifier: $0.0, titleVariants: [$0.1], image: UIImage(systemName: $0.2), repeats: true)
            }
            let t = CPVoiceControlTemplate(voiceControlStates: states)
            voiceTemplate = t
            ic?.presentTemplate(t, animated: true, completion: nil)
            screen.call("setTalking", true)
            await watchTalk(started: .now)
        }
    }

    private func watchTalk(started: Date) async {
        var shown = "listening"
        while Voice.shared.live {
            try? await Task.sleep(for: .milliseconds(400))
            let v = Voice.shared
            let id = Date.now.timeIntervalSince(v.lastJarvis) < 0.8 ? "speaking"
                : ["thinking", "processing"].contains(JarvisLink.shared.status) ? "thinking" : "listening"
            if id != shown { shown = id; voiceTemplate?.activateVoiceControlState(withIdentifier: id) }
            if Date.now.timeIntervalSince(v.lastSound) > 8, Date.now.timeIntervalSince(started) > 6 { endTalk() }
        }
        if voiceTemplate != nil { endTalk() }
    }

    func endTalk() {
        Voice.shared.stop()
        if voiceTemplate != nil {
            voiceTemplate = nil
            ic?.dismissTemplate(animated: true, completion: nil)
        }
        screen.call("setTalking", false)
    }

    func alert(_ text: String) {
        let ok = CPAlertAction(title: "OK", style: .cancel) { [weak self] _ in self?.ic?.dismissTemplate(animated: true, completion: nil) }
        ic?.presentTemplate(CPAlertTemplate(titleVariants: [text], actions: [ok]), animated: true, completion: nil)
    }
}
