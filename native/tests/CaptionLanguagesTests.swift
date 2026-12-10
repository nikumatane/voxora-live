import Foundation

@main
struct CaptionLanguagesTests {
    static func main() throws {
        let json = #"[{"code":"zh","name":"简体中文"},{"code":"fr","name":"法语"}]"#
        let languages = try CaptionLanguages(data: Data(json.utf8))
        precondition(languages.sources.map { $0.0 } == ["auto", "zh", "fr"])
        precondition(languages.targets.map { $0.0 } == ["zh", "fr"])
        precondition(languages.targets.last?.1 == "法语")
        for invalid in [
            "[]", "{}", json.replacingOccurrences(of: "zh", with: "en"),
            json.replacingOccurrences(of: "fr", with: "zh"),
            json.replacingOccurrences(of: "fr", with: "auto"),
            json.replacingOccurrences(of: "法语", with: ""),
        ] {
            precondition((try? CaptionLanguages(data: Data(invalid.utf8))) == nil)
        }
        print("CaptionLanguages tests passed")
    }
}
