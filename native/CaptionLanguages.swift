import Foundation

/// The build exports these choices from the same Core installation used for inference.
struct CaptionLanguages {
    static let defaultTarget = "zh"
    let targets: [(String, String)]
    var sources: [(String, String)] { [("auto", "自动识别")] + targets }

    private struct Entry: Decodable {
        let code, name: String
    }

    init(data: Data) throws {
        let entries = try JSONDecoder().decode([Entry].self, from: data)
        let codes = Set(entries.map(\.code))
        guard codes.contains(Self.defaultTarget), !codes.contains("auto"),
              codes.count == entries.count,
              entries.allSatisfy({ !$0.code.isEmpty && !$0.name.isEmpty }) else {
            throw CocoaError(.fileReadCorruptFile)
        }
        targets = entries.map { ($0.code, $0.name) }
    }

    static func bundled() throws -> CaptionLanguages {
        guard let url = Bundle.main.url(forResource: "languages", withExtension: "json") else {
            throw CocoaError(.fileNoSuchFile)
        }
        return try CaptionLanguages(data: Data(contentsOf: url))
    }
}
