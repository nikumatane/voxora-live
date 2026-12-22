// Paced local SpeechTranscriber benchmark. Uses only already-installed locales.
import AVFAudio
import CoreMedia
import Darwin
import Foundation
import Speech

private func now() -> UInt64 { DispatchTime.now().uptimeNanoseconds }
private func log(_ fields: [String: Any]) throws {
    var bytes = try JSONSerialization.data(withJSONObject: fields, options: [.sortedKeys])
    bytes.append(10)
    Foundation.FileHandle.standardOutput.write(bytes)
}

private struct InputError: Error, CustomStringConvertible {
    let description: String
    init(_ message: String) { description = message }
}

@main struct BenchmarkApple {
    @MainActor static func main() async {
        do {
            guard #available(macOS 26, *) else { throw InputError("Requires macOS 26 or later") }
            try await run()
        } catch {
            Foundation.FileHandle.standardError.write(Data("\(error)\n".utf8))
            exit(1)
        }
    }

    @available(macOS 26, *)
    @MainActor static func run() async throws {
        let args = CommandLine.arguments
        guard args.count == 3 || (args.count == 4 && args[3] == "--include-text") else {
            throw InputError("Usage: benchmark-apple zh_CN speech.wav [--include-text]")
        }
        let start = now()
        let installed = await SpeechTranscriber.installedLocales
        guard SpeechTranscriber.isAvailable,
              let locale = installed.first(where: { $0.identifier == args[1] }) else {
            throw InputError("Unavailable locale. Installed: \(installed.map(\.identifier).sorted())")
        }
        let transcriber = SpeechTranscriber(
            locale: locale, transcriptionOptions: [],
            reportingOptions: [.volatileResults, .fastResults], attributeOptions: [.audioTimeRange]
        )
        let formats = await transcriber.availableCompatibleAudioFormats
        guard let format = formats.first(where: { $0.sampleRate == 16000 && $0.channelCount == 1 }) else {
            throw InputError("Recognizer does not accept 16 kHz mono")
        }
        let file = try AVAudioFile(
            forReading: URL(fileURLWithPath: args[2]), commonFormat: format.commonFormat,
            interleaved: format.isInterleaved
        )
        guard file.length > 0, file.processingFormat.sampleRate == 16000,
              file.processingFormat.channelCount == 1 else {
            throw InputError("Expected nonempty 16 kHz mono audio")
        }
        let analyzer = SpeechAnalyzer(modules: [transcriber])
        try await analyzer.prepareToAnalyze(in: file.processingFormat)
        let (stream, feed) = AsyncStream.makeStream(of: AnalyzerInput.self)
        try await analyzer.start(inputSequence: stream)
        let epoch = now()
        try log(["event": "ready", "locale": locale.identifier, "load_ms": Double(epoch - start) / 1e6])
        let reader = Task { @MainActor in
            for try await result in transcriber.results {
                let elapsed = Double(now() - epoch) / 1e6
                let text = String(result.text.characters)
                var row: [String: Any] = [
                    "event": "update", "wall_ms": elapsed, "is_final": result.isFinal,
                    "start_ms": result.range.start.seconds * 1000,
                    "end_ms": result.range.end.seconds * 1000,
                    "characters": text.filter { $0.isLetter || $0.isNumber }.count
                ]
                if args.count == 4 { row["text"] = text }
                try log(row)
            }
        }
        defer { reader.cancel() }
        let bufferSize: AVAudioFrameCount = 512
        while file.framePosition < file.length {
            guard let buffer = AVAudioPCMBuffer(pcmFormat: file.processingFormat, frameCapacity: bufferSize) else {
                throw InputError("Cannot allocate audio frame")
            }
            try file.read(into: buffer, frameCount: bufferSize)
            guard buffer.frameLength > 0 else { throw InputError("Unexpected end of audio") }
            let deadline = epoch + UInt64(file.framePosition) * 62500
            let current = now()
            if current < deadline { try await Task.sleep(nanoseconds: deadline - current) }
            feed.yield(AnalyzerInput(buffer: buffer))
        }
        feed.finish()
        try await analyzer.finalizeAndFinishThroughEndOfInput()
        try await reader.value
        try log(["event": "done", "fed_ms": Double(file.framePosition) / 16,
                 "wall_ms": Double(now() - epoch) / 1e6])
    }
}
