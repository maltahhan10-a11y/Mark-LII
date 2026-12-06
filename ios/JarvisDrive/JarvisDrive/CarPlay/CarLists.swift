import CarPlay

// The car's lists: today's agenda (calendar, reminders, JARVIS's timers), the
// agent team, the weather, and destination search -> a road route on the map.

extension CarPlayScene: CPSearchTemplateDelegate {
    private func item(_ text: String, _ detail: String?, _ symbol: String, _ act: (() -> Void)? = nil) -> CPListItem {
        let i = CPListItem(text: text, detailText: detail, image: UIImage(systemName: symbol))
        if let act { i.handler = { _, done in act(); done() } }
        return i
    }

    private func push(_ title: String, _ sections: [CPListSection], empty: String) {
        let t = CPListTemplate(title: title, sections: sections)
        t.emptyViewTitleVariants = [empty]
        ic?.pushTemplate(t, animated: true, completion: nil)
    }

    func showAgenda() {
        Task {
            let g = Glance.shared
            await g.loadAgenda()
            let tf = Date.FormatStyle(date: .omitted, time: .shortened)
            var sections = [CPListSection(items: [item("Brief me on today", "JARVIS plans the rest of your day", "sparkles") { [weak self] in
                self?.beginTalk(say: "Give me a short spoken plan for the rest of my day: calendar, reminders, timers and the weather.")
            }])]
            let events = g.events.prefix(8).map { e -> CPListItem in
                let place = (e.location ?? "").trimmingCharacters(in: .whitespaces)
                let i = item(e.title ?? "Event", "\(e.startDate.formatted(tf))–\(e.endDate.formatted(tf))" + (place.isEmpty ? "" : " · \(place)"), "calendar",
                             place.isEmpty ? nil : { [weak self] in Task { await self?.navigate(place) } })
                if !place.isEmpty { i.accessoryType = .disclosureIndicator }
                return i
            }
            if !events.isEmpty { sections.append(CPListSection(items: events, header: "Calendar", sectionIndexTitle: nil)) }
            let reminders = g.reminders.map { r -> CPListItem in
                let due = r.dueDateComponents.flatMap { Calendar.current.date(from: $0) }
                let i = CPListItem(text: r.title ?? "Reminder", detailText: due.map { $0 < .now ? "Overdue" : $0.formatted(tf) } ?? "Tap when done",
                                   image: UIImage(systemName: "circle"))
                i.handler = { li, done in
                    (li as? CPListItem)?.setImage(UIImage(systemName: "checkmark.circle.fill"))
                    g.complete(r)
                    done()
                }
                return i
            }
            if !reminders.isEmpty { sections.append(CPListSection(items: reminders, header: "Reminders", sectionIndexTitle: nil)) }
            let timers = (state?.timers ?? []).map {
                item($0.label.isEmpty ? $0.kind.capitalized : $0.label,
                     $0.paused ? "Paused" : "\(String(format: "%d:%02d", $0.remaining / 60, $0.remaining % 60)) left", "timer")
            }
            if !timers.isEmpty { sections.append(CPListSection(items: timers, header: "JARVIS", sectionIndexTitle: nil)) }
            push("Agenda", sections, empty: "Nothing planned today")
        }
    }

    func showAgents() {
        var top = [item("New mission", "Say what the team should do", "plus.circle.fill") { [weak self] in
            self?.beginTalk(hint: "Tell me the mission — “start an agent team to …”")
        }]
        var sections: [CPListSection] = []
        if let m = state?.mission {
            top.insert(item("Mission briefing", m.title, "speaker.wave.2.fill") { [weak self] in
                self?.beginTalk(say: "Give me a twenty-second spoken update on the agent team's mission.")
            }, at: 0)
            sections.append(CPListSection(items: top))
            let icon = ["done": "checkmark.circle.fill", "failed": "exclamationmark.triangle.fill", "working": "gearshape.2.fill"]
            sections.append(CPListSection(items: m.agents.map { a in
                item("\(a.name) · \(a.role)", [a.status.capitalized, a.step].filter { !$0.isEmpty }.joined(separator: " — "), icon[a.status] ?? "hourglass")
            }, header: m.title, sectionIndexTitle: nil))
        } else {
            sections.append(CPListSection(items: top))
        }
        push("Agent team", sections, empty: "No mission yet")
    }

    func showWeather() {
        guard let w = Glance.shared.weather else { alert("No weather yet — waiting for your location."); return }
        let tf = Date.FormatStyle(date: .omitted, time: .shortened)
        let now = item("\(Int(w.temp.rounded()))° · \(Sky.text(w.code))",
                       "High \(Int(w.hi.rounded()))° · Low \(Int(w.lo.rounded()))° · \(w.rain)% rain · wind \(Int(w.wind.rounded())) km/h", Sky.symbol(w.code))
        let hours = w.hours.map { item("\($0.time.formatted(tf))  \(Int($0.temp.rounded()))°", Sky.text($0.code), Sky.symbol($0.code)) }
        let ask = item("Should I take an umbrella?", "Ask JARVIS about the weather", "bubble.left.fill") { [weak self] in
            self?.beginTalk(say: "In one sentence: what's the weather doing for the rest of today where I am, and anything I should prepare for?")
        }
        push("Weather", [CPListSection(items: [now, ask]), CPListSection(items: hours, header: "Next hours", sectionIndexTitle: nil)], empty: "")
    }

    func showSearch() {
        let t = CPSearchTemplate()
        t.delegate = self
        ic?.pushTemplate(t, animated: true, completion: nil)
    }

    func searchTemplate(_ t: CPSearchTemplate, updatedSearchText text: String, completionHandler: @escaping ([CPListItem]) -> Void) {
        Task {
            struct P: Decodable { let places: [Place] }
            var path = "/api/car/places?q=" + (text.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? "")
            if let l = Glance.shared.location { path += String(format: "&lat=%.5f&lon=%.5f", l.coordinate.latitude, l.coordinate.longitude) }
            let places = (try? await JarvisLink.shared.call("GET", path, as: P.self).places) ?? []
            completionHandler(places.map { p in
                let i = CPListItem(text: p.name, detailText: p.address, image: UIImage(systemName: "mappin.circle.fill"))
                i.userInfo = ["name": p.name, "lat": p.lat, "lon": p.lon]
                return i
            })
        }
    }

    func searchTemplate(_ t: CPSearchTemplate, selectedResult item: CPListItem, completionHandler: @escaping () -> Void) {
        if let p = item.userInfo as? [String: Any], let name = p["name"] as? String {
            Task { await navigate(name, lat: p["lat"] as? Double, lon: p["lon"] as? Double) }
        }
        completionHandler()
    }

    // ── routes ─────────────────────────────────────────────────────────────
    func navigate(_ name: String, lat: Double? = nil, lon: Double? = nil) async {
        struct R: Decodable { let ok: Bool; let route: Route?; let error: String? }
        var body: [String: Any] = ["to": name]
        if let lat, let lon { body["to_lat"] = lat; body["to_lon"] = lon }
        if let l = Glance.shared.location { body["lat"] = l.coordinate.latitude; body["lon"] = l.coordinate.longitude }
        do {
            let r = try await JarvisLink.shared.call("POST", "/api/car/route", body, as: R.self)
            guard let route = r.route else { alert(r.error ?? "No route found."); return }
            show(route)
        } catch {
            alert(error.localizedDescription)
        }
    }

    func show(_ r: Route) {
        route = r
        screen.callEncoded("setRoute", r)
        setMode("map")
        ic?.popToRootTemplate(animated: true, completion: nil)
    }

    func endRoute() {
        route = nil
        screen.call("setRoute")
        refreshButtons()
    }
}
