import SwiftUI
import WidgetKit

// The JARVIS dash widget: reactor rings, the time, the weather and what's next.
// iOS shows small widgets on the CarPlay dashboard -- no CarPlay entitlement
// needed -- as well as on the Home and Lock Screens.

struct DashEntry: TimelineEntry {
    let date: Date
    let snap: Snapshot?
}

struct DashProvider: TimelineProvider {
    func placeholder(in context: Context) -> DashEntry { DashEntry(date: .now, snap: Snapshot(temp: 24, code: 1, hi: 29, lo: 18, next: "15:00 · Lab")) }
    func getSnapshot(in context: Context, completion: @escaping (DashEntry) -> Void) { completion(DashEntry(date: .now, snap: Snapshot.load())) }
    func getTimeline(in context: Context, completion: @escaping (Timeline<DashEntry>) -> Void) {
        completion(Timeline(entries: [DashEntry(date: .now, snap: Snapshot.load())], policy: .after(.now.addingTimeInterval(900))))
    }
}

struct DashView: View {
    let entry: DashEntry
    private let cyan = Color(red: 0, green: 0.83, blue: 1)

    var body: some View {
        ZStack {
            ForEach(0..<3) { i in
                Circle()
                    .trim(from: 0.06 * Double(i), to: 0.86 - 0.12 * Double(i))
                    .stroke(cyan.opacity(0.55 - 0.15 * Double(i)), style: StrokeStyle(lineWidth: 2.5 - 0.6 * Double(i), dash: i == 1 ? [3, 4] : []))
                    .rotationEffect(.degrees(Double(i) * 70 - 90))
                    .padding(CGFloat(i) * 9)
            }
            Circle().fill(RadialGradient(colors: [.white, cyan, .clear], center: .center, startRadius: 1, endRadius: 22)).frame(width: 30, height: 30)
                .offset(y: -26).opacity(0.85)
            VStack(spacing: 2) {
                Spacer()
                Text(entry.date, style: .time).font(.system(size: 22, weight: .bold, design: .rounded)).monospacedDigit()
                if let s = entry.snap, let t = s.temp, let c = s.code {
                    Label("\(Int(t.rounded()))°", systemImage: Sky.symbol(c)).font(.caption.weight(.semibold)).foregroundStyle(cyan)
                }
                if let next = entry.snap?.next { Text(next).font(.caption2).lineLimit(1).foregroundStyle(.secondary) }
            }
        }
        .foregroundStyle(.white)
    }
}

struct JarvisDash: Widget {
    var body: some WidgetConfiguration {
        StaticConfiguration(kind: "JarvisDash", provider: DashProvider()) { entry in
            DashView(entry: entry).containerBackground(Color(red: 0.01, green: 0.03, blue: 0.06), for: .widget)
        }
        .configurationDisplayName("JARVIS")
        .description("The time, the weather and what's next — on CarPlay too.")
        .supportedFamilies([.systemSmall])
    }
}

@main struct JarvisWidgets: WidgetBundle {
    var body: some Widget { JarvisDash() }
}
