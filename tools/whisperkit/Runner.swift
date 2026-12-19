// Compiled with the WhisperKit sources for access to the local tokenizer initializer.
import ArgmaxCore
import AVFoundation
import Darwin
import Foundation

private enum InputError: String, Error {
    case usage = "usage: runner MODEL_DIRECTORY TOKENIZER_DIRECTORY"
    case request = "expected WAV path, tab, and 0 or 1"
    case audio = "expected a nonempty 16 kHz mono audio window"
}

private func now() -> UInt64 { DispatchTime.now().uptimeNanoseconds }

private func emit(_ fields: [String: Any]) throws {
    var event = fields
    var usage = rusage()
    if getrusage(RUSAGE_SELF, &usage) == 0 {
        event["peak_rss_mb"] = Double(usage.ru_maxrss) / 1_048_576
    }
    var data = try JSONSerialization.data(withJSONObject: event)
    data.append(10)
    FileHandle.standardOutput.write(data)
}

private func readSamples(_ file: URL) throws -> [Float] {
    let wav = try AVAudioFile(forReading: file)
    guard wav.processingFormat.sampleRate == 16_000, wav.processingFormat.channelCount == 1,
          let count = AVAudioFrameCount(exactly: wav.length), count > 0,
          let buffer = AVAudioPCMBuffer(pcmFormat: wav.processingFormat, frameCapacity: count)
    else { throw InputError.audio }
    try wav.read(into: buffer)
    guard let channel = buffer.floatChannelData?[0], buffer.frameLength > 0 else { throw InputError.audio }
    return Array(UnsafeBufferPointer(start: channel, count: Int(buffer.frameLength)))
}

private func record(_ segment: TranscriptionSegment) -> [String: Any] {
    let words: [[String: Any]] = (segment.words ?? []).map { word in
        ["word": word.word, "start": word.start, "end": word.end, "probability": word.probability]
    }
    return [
        "start": segment.start, "end": segment.end, "text": segment.text, "words": words,
        "avg_logprob": segment.avgLogprob, "temperature": segment.temperature,
        "no_speech_prob": segment.noSpeechProb,
    ]
}

@main
struct Runner {
    private static func run() async throws {
        let args = CommandLine.arguments
        guard args.count == 3 else { throw InputError.usage }
        let model = URL(fileURLWithPath: args[1], isDirectory: true)
        let tokenizer = URL(fileURLWithPath: args[2], isDirectory: true)
        let start = now()
        let config = WhisperKitConfig(
            modelFolder: model.path, tokenizerFolder: tokenizer, computeOptions: ModelComputeOptions(),
            verbose: false, prewarm: false, load: false, download: false
        )
        let kit = try await WhisperKit(config)
        // Loading the local tokenizer explicitly also prevents a Hub fallback on bad JSON.
        let hub = HubApiWrapper(downloadBase: tokenizer, hfToken: "")
        let local = try await AutoTokenizerWrapper.from(modelFolder: tokenizer, hubApi: hub)
        kit.tokenizer = WhisperTokenizerWrapper(tokenizer: local, at: tokenizer)
        kit.textDecoder.isModelMultilingual = true
        try await kit.loadModels()
        try emit([
            "event": "ready", "load_ms": Double(now() - start) / 1e6, "backend": "WhisperKit 1.2.0",
            "model": model.lastPathComponent.replacingOccurrences(of: "openai_whisper-", with: ""),
            "compute": "cpuAndNeuralEngine",
        ])

        while let line = readLine() {
            let parts = line.split(separator: "\t", omittingEmptySubsequences: false)
            guard parts.count == 2, !parts[0].isEmpty, parts[1] == "0" || parts[1] == "1"
            else { throw InputError.request }
            let aligned = parts[1] == "1"
            let samples = try readSamples(URL(fileURLWithPath: String(parts[0])))
            let options = DecodingOptions(
                task: .transcribe, language: "ja", temperature: 0,
                temperatureFallbackCount: aligned ? 0 : 5,
                skipSpecialTokens: true, wordTimestamps: aligned
            )
            let began = now()
            let results = try await kit.transcribe(audioArray: samples, decodeOptions: options)
            let elapsed = Double(now() - began) / 1e6
            try emit([
                "event": "result", "elapsed_ms": elapsed, "samples": samples.count,
                "word_timestamps": aligned, "language": results.first?.language ?? "",
                "segments": results.flatMap { $0.segments }.map(record),
            ])
        }
    }

    static func main() async {
        do {
            try await run()
        } catch {
            let message = (error as? InputError)?.rawValue ?? String(describing: error)
            FileHandle.standardError.write(Data("WhisperKit benchmark: \(message)\n".utf8))
            exit(1)
        }
    }
}
