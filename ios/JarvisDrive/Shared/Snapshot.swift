import Foundation

// What the app last knew, shared with the CarPlay / Home Screen widget through
// the app group: the weather, what's next, and JARVIS's state.

struct Snapshot: Codable {
    static let group = "group.com.marklii.jarvisdrive"

    var temp: Double?
    var code: Int?
    var hi: Double?
    var lo: Double?
    var next: String?
    var status = "offline"
    var updated = Date()

    static func load() -> Snapshot? {
        guard let d = UserDefaults(suiteName: group)?.data(forKey: "snapshot") else { return nil }
        return try? JSONDecoder().decode(Snapshot.self, from: d)
    }

    func save() {
        if let d = try? JSONEncoder().encode(self) { UserDefaults(suiteName: Self.group)?.set(d, forKey: "snapshot") }
    }
}

/// WMO weather codes -> words and an SF Symbol.
enum Sky {
    static func text(_ c: Int) -> String {
        switch c {
        case 0, 1: "Clear"
        case 2, 3: "Cloudy"
        case 45, 48: "Fog"
        case 71...77, 85, 86: "Snow"
        case 95...: "Storms"
        default: "Rain"
        }
    }

    static func symbol(_ c: Int) -> String {
        switch c {
        case 0, 1: "sun.max.fill"
        case 2, 3: "cloud.fill"
        case 45, 48: "cloud.fog.fill"
        case 71...77, 85, 86: "cloud.snow.fill"
        case 95...: "cloud.bolt.rain.fill"
        default: "cloud.rain.fill"
        }
    }
}
