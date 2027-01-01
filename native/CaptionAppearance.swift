import Foundation

/// The controller and the separate overlay process share this value at launch.
struct CaptionAppearance: Codable, Equatable {
    enum Layout: String, Codable, CaseIterable {
        case floating, classic, bubbles, reading
    }

    var layout: Layout = .floating
    var anchor = 7 // Row major, from top left (0) to bottom right (8).
    static let verticalOffsetRange = -25.0...25.0
    // Older v1 presets omit this key. Positive percentages move the panel up.
    private var verticalOffsetPercent: Double?
    var verticalOffset: Double {
        get { verticalOffsetPercent ?? 0 }
        set { verticalOffsetPercent = newValue == 0 ? nil : newValue }
    }
    var displayID: UInt32 = 0 // Automatic
    var fontSize: Double = 24
    var widthPercent: Double = 66
    var opacity: Double = 0.78
    var textRGB = 0xffffff
    var history = 4
    var holdSeconds: Double = 8 // Zero keeps the latest captions visible.
    var sourceFirst = false
    var bilingual = true

    var isList: Bool { layout == .bubbles || layout == .reading }
    var lightBackground: Bool { textRGB == 0x202124 }

    mutating func select(_ newLayout: Layout) {
        guard newLayout != layout else { return }
        layout = newLayout
        anchor = isList ? 8 : 7
        switch layout {
        case .floating: widthPercent = 66
        case .classic: widthPercent = 85
        case .bubbles: widthPercent = 30
        case .reading: widthPercent = 36
        }
    }

    private static let presetKey = "captionAppearance.v1"
    private static let environmentKey = "VOXORA_CAPTION_APPEARANCE"

    func save(in defaults: UserDefaults = .standard) throws {
        defaults.set(try JSONEncoder().encode(self), forKey: Self.presetKey)
    }

    static func saved(in defaults: UserDefaults = .standard) -> Self {
        decode(defaults.data(forKey: presetKey))
    }

    func configure(_ environment: inout [String: String]) throws {
        environment[Self.environmentKey] = String(decoding: try JSONEncoder().encode(self), as: UTF8.self)
        environment["VOXORA_OVERLAY_V2"] = "1"
    }

    static func fromEnvironment(_ environment: [String: String] = ProcessInfo.processInfo.environment) -> Self {
        decode(environment[environmentKey].map { Data($0.utf8) })
    }

    private static func decode(_ data: Data?) -> Self {
        guard let data, let value = try? JSONDecoder().decode(Self.self, from: data),
              (0...8).contains(value.anchor), (16...40).contains(value.fontSize),
              Self.verticalOffsetRange.contains(value.verticalOffset),
              (20...95).contains(value.widthPercent), (0...1).contains(value.opacity),
              (0...0xffffff).contains(value.textRGB), (2...6).contains(value.history),
              (0...30).contains(value.holdSeconds) else { return Self() }
        return value
    }
}
