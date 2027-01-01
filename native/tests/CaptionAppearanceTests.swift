import Foundation

@main
struct CaptionAppearanceTests {
    static func main() throws {
        let suite = "test.caption-appearance." + UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }

        var settings = CaptionAppearance.saved(in: defaults)
        precondition(settings.layout == .floating && settings.anchor == 7)
        precondition(settings.verticalOffset == 0)
        precondition(CaptionAppearance.fromEnvironment([:]) == settings)
        var environment = ["VOXORA_LIVE": "/engine"]

        let legacy = """
        {"layout":"reading","anchor":5,"displayID":1234,"fontSize":28,"widthPercent":36,
         "opacity":0.6,"textRGB":255,"history":3,"holdSeconds":5,"sourceFirst":true,"bilingual":false}
        """
        defaults.set(Data(legacy.utf8), forKey: "captionAppearance.v1")
        let stored = CaptionAppearance.saved(in: defaults)
        precondition(stored.layout == .reading && stored.anchor == 5 && stored.fontSize == 28)
        precondition(stored.verticalOffset == 0)
        var reset = stored
        reset.verticalOffset = 12
        reset.verticalOffset = 0
        precondition(reset == stored)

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
            settings.verticalOffset = settings.isList ? -8 : 12
            try settings.save(in: defaults)
            precondition(CaptionAppearance.saved(in: defaults) == settings)
            try settings.configure(&environment)
            precondition(environment["VOXORA_LIVE"] == "/engine")
            precondition(environment["VOXORA_OVERLAY_V2"] == "1")
            precondition(CaptionAppearance.fromEnvironment(environment) == settings)
        }
        settings.verticalOffset = 26
        try settings.configure(&environment)
        precondition(CaptionAppearance.fromEnvironment(environment) == CaptionAppearance())
        settings.verticalOffset = 0
        settings.history = -1
        try settings.configure(&environment)
        precondition(CaptionAppearance.fromEnvironment(environment) == CaptionAppearance())
        environment["VOXORA_CAPTION_APPEARANCE"] = "invalid"
        precondition(CaptionAppearance.fromEnvironment(environment) == CaptionAppearance())
        print("CaptionAppearance tests passed")
    }
}
