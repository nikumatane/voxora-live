import Foundation

/// Input, options and the complete SRT belong to one run, independent of later UI changes.
struct FileJob {
    let input: URL
    let output: URL
    let suggestedName: String
    let arguments: [String]
    private let bilingual: Bool
    private(set) var durationMS: Int?
    private(set) var processedMS = 0
    private(set) var captions: [LiveSession.Caption] = []
    private(set) var count = 0
    private(set) var exported = false
    private var done = false

    private struct Event: Decodable {
        enum Kind: String, Decodable { case start, progress, cue, done }
        let event: Kind
        let duration_ms, processed_ms, start_ms, end_ms, count: Int?
        let source_text, target_text: String?
    }

    init(input: URL, source: String, target: String, bilingual: Bool, context: Bool,
         smart: Bool, glossary: URL? = nil) throws {
        let directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("Voxora-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false,
                                                attributes: [.posixPermissions: 0o700])
        self.input = input
        output = directory.appendingPathComponent("captions.srt")
        self.bilingual = bilingual && source != target
        let suffix = self.bilingual ? ".bilingual.srt" : ".srt"
        suggestedName = input.deletingPathExtension().lastPathComponent + "." + target + suffix
        var args = ["file", input.path, "--output", output.path, "--source", source,
                    "--target", target, "--asr-device", "mps"]
        if context && source != target { args.append("--context") }
        if smart { args.append("--smart") }
        if self.bilingual { args.append("--bilingual") }
        if let glossary, source != target { args += ["--glossary", glossary.path] }
        arguments = args
    }

    mutating func receive(_ line: Data) throws {
        let record = try JSONDecoder().decode(Event.self, from: line)
        let invalid = CocoaError(.fileReadCorruptFile)
        guard !done else { throw invalid }
        switch record.event {
        case .start:
            if let ms = record.duration_ms, ms > 0 { durationMS = ms }
        case .progress:
            guard let ms = record.processed_ms else { throw invalid }
            processedMS = ms
        case .cue:
            guard let start = record.start_ms, let end = record.end_ms, end > start,
                  let source = record.source_text, let target = record.target_text else { throw invalid }
            captions.append(LiveSession.Caption(source: bilingual && source != target ? source : "",
                                                target: target, startMS: start))
            if captions.count > 50 { captions.removeFirst() }
            count += 1
        case .done:
            guard count > 0, record.count == count else { throw invalid }
            done = true
        }
    }

    var complete: Bool {
        guard done, let values = try? output.resourceValues(forKeys: [.fileSizeKey, .isRegularFileKey])
        else { return false }
        return values.isRegularFile == true && (values.fileSize ?? 0) > 0
    }

    mutating func export(to url: URL) throws {
        guard url.standardizedFileURL != input.standardizedFileURL else {
            throw CocoaError(.fileWriteFileExists)
        }
        // copyItem refuses existing destinations, including the original media.
        try FileManager.default.copyItem(at: output, to: url)
        exported = true
    }

    func discard() {
        do {
            try FileManager.default.removeItem(at: output.deletingLastPathComponent())
        } catch {
            NSLog("Voxora Live 无法移除临时字幕：%@", error.localizedDescription)
        }
    }
}
