import Foundation

@main
struct CaptionAppearanceTests {
    static func main() throws {
        let suite = "test.caption-appearance." + UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }

        var settings = CaptionAppearance.saved(in: defaults)
        precondition(settings.layout == .floating && settings.anchor == 7)
        precondition(CaptionAppearance.fromEnvironment([:]) == settings)
        var environment = ["VOXORA_LIVE": "/engine"]
        for layout in CaptionAppearance.Layout.allCases {
            settings.select(layout)
            precondition(settings.anchor == (settings.isList ? 8 : 7))
            settings.anchor = 0
            settings.select(layout)
            precondition(settings.anchor == 0)
            settings.displayID = 1234
            settings.textRGB = 0x202124
            settings.sourceFirst = true
            settings.holdSeconds = 0
            settings.history = 6
            try settings.save(in: defaults)
            precondition(CaptionAppearance.saved(in: defaults) == settings)
            try settings.configure(&environment)
            precondition(environment["VOXORA_LIVE"] == "/engine")
            precondition(environment["VOXORA_OVERLAY_V2"] == "1")
            precondition(CaptionAppearance.fromEnvironment(environment) == settings)
        }
        settings.history = -1
        try settings.configure(&environment)
        precondition(CaptionAppearance.fromEnvironment(environment) == CaptionAppearance())
        environment["VOXORA_CAPTION_APPEARANCE"] = "invalid"
        precondition(CaptionAppearance.fromEnvironment(environment) == CaptionAppearance())
        print("CaptionAppearance tests passed")
    }
}
