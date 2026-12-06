import CoreLocation
import EventKit
import Foundation

// What the dash shows that the phone already knows: where the car is, the
// weather there (Open-Meteo, keyless), and today's calendar and reminders
// (the iPhone's own -- the Mac's Reminders sync to them through iCloud).

struct Weather: Codable {
    struct Hour: Codable { let time: Date; let temp: Double; let code: Int }
    let temp: Double
    let code: Int
    let wind: Double
    let hi: Double
    let lo: Double
    let rain: Int
    let hours: [Hour]
}

@MainActor final class Glance: NSObject, ObservableObject, CLLocationManagerDelegate {
    static let shared = Glance()

    @Published private(set) var weather: Weather?
    @Published private(set) var reminders: [EKReminder] = []
    @Published private(set) var events: [EKEvent] = []
    @Published private(set) var location: CLLocation?
    var onChange: (() -> Void)?
    var onLocation: ((CLLocation) -> Void)?

    let store = EKEventStore()
    private let lm = CLLocationManager()
    private var weatherAt: (Date, CLLocation)?
    private var started = false

    func start() {
        guard !started else { return }
        started = true
        lm.delegate = self
        lm.desiredAccuracy = kCLLocationAccuracyBestForNavigation
        lm.activityType = .automotiveNavigation
        lm.requestWhenInUseAuthorization()
        lm.startUpdatingLocation()
        Task {
            _ = try? await store.requestFullAccessToReminders()
            _ = try? await store.requestFullAccessToEvents()
            await refresh()
        }
    }

    func refresh() async {
        await loadAgenda()
        if let l = location { await loadWeather(l) }
        onChange?()
    }

    /// The next thing today, in a few words: an event first, then a reminder.
    var next: String? {
        let f = Date.FormatStyle(date: .omitted, time: .shortened)
        if let e = events.first(where: { $0.endDate > .now }) {
            return "\(e.startDate <= .now ? "Now" : e.startDate.formatted(f)) · \(e.title ?? "Event")"
        }
        if let r = reminders.first { return "Reminder · \(r.title ?? "")" }
        return nil
    }

    func loadAgenda() async {
        let cal = Calendar.current
        let end = cal.date(bySettingHour: 23, minute: 59, second: 59, of: .now) ?? .now
        if EKEventStore.authorizationStatus(for: .event) == .fullAccess {
            events = store.events(matching: store.predicateForEvents(withStart: .now.addingTimeInterval(-3600), end: end, calendars: nil))
                .filter { !$0.isAllDay && $0.endDate > .now }
                .sorted { $0.startDate < $1.startDate }
        }
        guard EKEventStore.authorizationStatus(for: .reminder) == .fullAccess else { return }
        let all: [EKReminder] = await withCheckedContinuation { c in
            store.fetchReminders(matching: store.predicateForIncompleteReminders(withDueDateStarting: nil, ending: nil, calendars: nil)) {
                c.resume(returning: $0 ?? [])
            }
        }
        let due = { (r: EKReminder) in r.dueDateComponents.flatMap { cal.date(from: $0) } }
        reminders = Array(all.filter { (due($0) ?? .distantPast) <= end }      // due today, overdue, or undated
            .sorted { (due($0) ?? .distantFuture) < (due($1) ?? .distantFuture) }
            .prefix(15))
    }

    func complete(_ r: EKReminder) {
        r.isCompleted = true
        try? store.save(r, commit: true)
        reminders.removeAll { $0 == r }
        onChange?()
    }

    func loadWeather(_ l: CLLocation) async {
        if let (at, from) = weatherAt, Date.now.timeIntervalSince(at) < 900, l.distance(from: from) < 5000 { return }
        var c = URLComponents(string: "https://api.open-meteo.com/v1/forecast")!
        c.queryItems = [
            .init(name: "latitude", value: String(format: "%.3f", l.coordinate.latitude)),
            .init(name: "longitude", value: String(format: "%.3f", l.coordinate.longitude)),
            .init(name: "current", value: "temperature_2m,weather_code,wind_speed_10m"),
            .init(name: "hourly", value: "temperature_2m,weather_code"),
            .init(name: "daily", value: "temperature_2m_max,temperature_2m_min,precipitation_probability_max"),
            .init(name: "forecast_days", value: "2"), .init(name: "timezone", value: "auto"), .init(name: "timeformat", value: "unixtime"),
        ]
        struct R: Decodable {
            struct C: Decodable { let temperature_2m: Double; let weather_code: Int; let wind_speed_10m: Double }
            struct H: Decodable { let time: [Double]; let temperature_2m: [Double]; let weather_code: [Int] }
            struct D: Decodable { let temperature_2m_max: [Double]; let temperature_2m_min: [Double]; let precipitation_probability_max: [Int?] }
            let current: C; let hourly: H; let daily: D
        }
        guard let u = c.url, let (d, _) = try? await URLSession.shared.data(from: u), let r = try? JSONDecoder().decode(R.self, from: d) else { return }
        let now = Date.now.timeIntervalSince1970 - 3600
        let hours = r.hourly.time.indices.filter { r.hourly.time[$0] >= now }.prefix(8).map {
            Weather.Hour(time: Date(timeIntervalSince1970: r.hourly.time[$0]), temp: r.hourly.temperature_2m[$0], code: r.hourly.weather_code[$0])
        }
        weather = Weather(temp: r.current.temperature_2m, code: r.current.weather_code, wind: r.current.wind_speed_10m,
                          hi: r.daily.temperature_2m_max.first ?? r.current.temperature_2m, lo: r.daily.temperature_2m_min.first ?? r.current.temperature_2m,
                          rain: (r.daily.precipitation_probability_max.first ?? nil) ?? 0, hours: Array(hours))
        weatherAt = (.now, l)
        Snapshot(temp: weather?.temp, code: weather?.code, hi: weather?.hi, lo: weather?.lo, next: next, status: JarvisLink.shared.status).save()
    }

    nonisolated func locationManager(_ manager: CLLocationManager, didUpdateLocations locs: [CLLocation]) {
        guard let l = locs.last else { return }
        Task { @MainActor in
            let first = self.location == nil
            self.location = l
            self.onLocation?(l)
            if first || self.weatherAt == nil { await self.loadWeather(l); self.onChange?() }
        }
    }
}
