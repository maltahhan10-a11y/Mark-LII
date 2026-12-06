import AppIntents
import SwiftUI

// JARVIS Drive: JARVIS on CarPlay. The phone screen is just pairing and a
// status check -- the car is where it lives (CarPlay/CarPlayScene.swift), plus
// Siri's "Ask JARVIS", which works in any CarPlay car without Apple's approval.

@main struct JarvisDriveApp: App {
    var body: some Scene {
        WindowGroup { PhoneView() }
    }
}

struct PhoneView: View {
    @ObservedObject private var link = JarvisLink.shared
    @ObservedObject private var voice = Voice.shared
    @ObservedObject private var glance = Glance.shared
    @State private var host = UserDefaults.standard.string(forKey: "host") ?? ""
    @State private var key = ""
    @State private var question = ""
    @State private var answer = ""
    @State private var busy = false

    var body: some View {
        NavigationStack {
            Form {
                if link.paired { paired } else { pairing }
                Section("In the car") {
                    Label("Plug in or connect to CarPlay: JARVIS shows up with the reactor, the map, your agenda, agents and weather.", systemImage: "car.fill")
                    Label("Hands-free anywhere: “Hey Siri, ask JARVIS …”", systemImage: "waveform")
                }
            }
            .navigationTitle("JARVIS Drive")
            .tint(Color(red: 0, green: 0.83, blue: 1))
        }
        .preferredColorScheme(.dark)
        .onAppear { if link.paired { Glance.shared.start(); link.listen() } }
    }

    private var pairing: some View {
        Section {
            TextField("Mac address (name.ts.net or 192.168.x.x)", text: $host)
                .textInputAutocapitalization(.never).autocorrectionDisabled().keyboardType(.URL)
            TextField("One-time key from JARVIS › Remote Control", text: $key)
                .textInputAutocapitalization(.characters).autocorrectionDisabled()
            Button(busy ? "Waiting for your Mac…" : "Pair") {
                busy = true
                Task {
                    do { try await link.pair(host: host, key: key); Glance.shared.start(); link.listen() }
                    catch { link.note = error.localizedDescription }
                    busy = false
                }
            }.disabled(busy || host.isEmpty || key.isEmpty)
            if !link.note.isEmpty { Text(link.note).font(.footnote).foregroundStyle(.secondary) }
        } header: { Text("Pair with JARVIS") } footer: {
            Text("The Mac must approve it (Touch ID). Only paired devices get in, and you can revoke them from JARVIS.")
        }
    }

    @ViewBuilder private var paired: some View {
        Section("JARVIS") {
            LabeledContent("Mac", value: link.host)
            LabeledContent("Status", value: link.status.capitalized)
            if let w = glance.weather {
                Label("\(Int(w.temp.rounded()))° · \(Sky.text(w.code)) · H \(Int(w.hi.rounded()))° L \(Int(w.lo.rounded()))°", systemImage: Sky.symbol(w.code))
            }
            if let next = glance.next { Label(next, systemImage: "calendar") }
            Button(voice.live ? "Stop talking" : "Talk to JARVIS") {
                if voice.live { voice.stop() } else { Task { try? await voice.start() } }
            }
        }
        Section("Ask") {
            TextField("Ask JARVIS something", text: $question).onSubmit(ask)
            if !answer.isEmpty { Text(answer).font(.callout) }
        }
        Section { Button("Unpair this iPhone", role: .destructive) { link.forget() } }
    }

    private func ask() {
        let q = question
        answer = "…"
        Task { answer = (try? await link.ask(q)) ?? "JARVIS didn't answer." }
    }
}

// ── Siri: "Ask JARVIS ..." -- spoken in CarPlay, no entitlement needed ──────
struct AskJarvis: AppIntent {
    static let title: LocalizedStringResource = "Ask JARVIS"
    static let description = IntentDescription("Ask JARVIS on your Mac and hear the answer. Works hands-free through Siri in CarPlay.")
    static let openAppWhenRun = false

    @Parameter(title: "Question", requestValueDialog: "What should I ask JARVIS?")
    var question: String

    @MainActor func perform() async throws -> some IntentResult & ProvidesDialog {
        let reply = try await JarvisLink.shared.ask(question)          // the Mac adds the "driving" note
        return .result(dialog: "\(reply)")
    }
}

struct JarvisShortcuts: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(intent: AskJarvis(), phrases: ["Ask \(.applicationName)", "Talk to \(.applicationName)", "Hey \(.applicationName)"],
                    shortTitle: "Ask JARVIS", systemImageName: "waveform")
    }
}
