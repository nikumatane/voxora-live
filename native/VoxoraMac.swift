// Audio enters via ScreenCaptureKit only in the capture subcommand.
import AppKit
import ScreenCaptureKit

private let timingEnabled = ProcessInfo.processInfo.environment["VOXORA_TIMING"] == "1"
private let metrics = DispatchQueue(label: "voxora.metrics")

private func report(_ event: [String: Any]) {
    metrics.async {
        guard let json = try? JSONSerialization.data(withJSONObject: event) else { return }
        var line = Data("voxora-metrics: ".utf8)
        line.append(json)
        line.append(10)
        FileHandle.standardError.write(line)
    }
}

// Only accessed on the serial audio callback queue. Use emitted sample counts
// for the PCM timeline, even if the host timestamps are missing or discontinuous.
struct CaptureTiming {
    private var frames = 0
    private var lastReport = 0
    private var count = 0
    private var valid = 0
    private var captureMS = 0.0
    private var pcmMS = 0.0

    mutating func record(pts: CMTime, callback: CMTime, samples: Int,
                         pcmNS: UInt64) -> [String: Any]? {
        frames += samples
        count += 1
        pcmMS += Double(pcmNS) / 1e6
        var endNS: Int64?
        if pts.isNumeric, pts.epoch == 0, pts.value >= 0 {
            let end = pts + CMTime(value: Int64(samples), timescale: 16_000)
            let delay = (callback - end).seconds
            // Reject future timestamps and apparent clock mismatches (>10 s).
            if (0...10).contains(delay) {
                endNS = end.convertScale(1_000_000_000, method: .default).value
                captureMS += delay * 1000
                valid += 1
            }
        }
        guard lastReport == 0 || frames - lastReport >= 16_000 else { return nil }
        let event: [String: Any] = [
            "event": "capture", "samples": count, "valid_samples": valid,
            "capture_ms": valid > 0 ? captureMS / Double(valid) : NSNull(),
            "pcm_ms": pcmMS / Double(count), "end_ms": frames / 16,
            "end_ns": endNS as Any,
        ]
        lastReport = frames
        count = 0
        valid = 0
        captureMS = 0
        pcmMS = 0
        return event
    }
}

private func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data(("voxora-mac: " + message + "\n").utf8))
    exit(1)
}

private final class AudioSink: NSObject, SCStreamOutput, SCStreamDelegate {
    private var timing = CaptureTiming()

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        fail(error.localizedDescription)
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sample: CMSampleBuffer,
                of type: SCStreamOutputType) {
        let callback = timingEnabled ? CMClockGetTime(CMClockGetHostTimeClock()) : .invalid
        guard type == .audio, sample.isValid, sample.dataReadiness == .ready,
              sample.numSamples > 0 else { return }
        guard let format = sample.formatDescription?.audioStreamBasicDescription,
              format.mSampleRate == 16000, format.mChannelsPerFrame == 1,
              format.mFormatID == kAudioFormatLinearPCM,
              format.mFormatFlags & kAudioFormatFlagIsFloat != 0,
              format.mBitsPerChannel == 32 else {
            fail("Expected mono float32 audio at 16 kHz from ScreenCaptureKit.")
        }
        do {
            let start = timingEnabled ? DispatchTime.now().uptimeNanoseconds : 0
            try sample.withAudioBufferList { buffers, _ in
                guard let audio = buffers.first, let bytes = audio.mData else { return }
                let floats = UnsafeBufferPointer(
                    start: bytes.assumingMemoryBound(to: Float.self),
                    count: Int(audio.mDataByteSize) / MemoryLayout<Float>.size)
                let pcm = floats.map { Int16(max(-32768, min(32767, $0 * 32768))).littleEndian }
                try pcm.withUnsafeBytes { try FileHandle.standardOutput.write(contentsOf: Data($0)) }
                if timingEnabled {
                    let elapsed = DispatchTime.now().uptimeNanoseconds - start
                    if let event = timing.record(pts: sample.presentationTimeStamp, callback: callback,
                                                 samples: pcm.count, pcmNS: elapsed) {
                        report(event)
                    }
                }
            }
        } catch {
            fail(error.localizedDescription)
        }
    }
}

private func beginCapture(bundle: String?, sink: AudioSink) async throws -> SCStream {
    let content = try await SCShareableContent.excludingDesktopWindows(
        true, onScreenWindowsOnly: false)
    guard let display = content.displays.first else { fail("No display available.") }
    let filter: SCContentFilter
    if let bundle {
        let apps = content.applications.filter { $0.bundleIdentifier == bundle }
        guard !apps.isEmpty else { fail("App not found: \(bundle)") }
        filter = SCContentFilter(display: display, including: apps, exceptingWindows: [])
    } else {
        filter = SCContentFilter(display: display, excludingWindows: [])
    }
    let config = SCStreamConfiguration()
    config.capturesAudio = true
    config.excludesCurrentProcessAudio = true
    config.sampleRate = 16000
    config.channelCount = 1
    // Only register an audio output. Keep the unused video stream inexpensive.
    config.width = 2
    config.height = 2
    config.minimumFrameInterval = CMTime(value: 1, timescale: 1)
    let stream = SCStream(filter: filter, configuration: config, delegate: sink)
    try stream.addStreamOutput(sink, type: .audio, sampleHandlerQueue: DispatchQueue(label: "voxora.audio"))
    try await stream.startCapture()
    return stream
}

@MainActor
private final class SubtitlePanel {
    let panel = NSPanel(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel],
                        backing: .buffered, defer: false)
    let label = NSTextField(wrappingLabelWithString: "")
    var expiry: Timer?

    init() {
        panel.isOpaque = false
        panel.backgroundColor = .black.withAlphaComponent(0.75)
        panel.level = .floating
        panel.ignoresMouseEvents = true
        panel.hidesOnDeactivate = false
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        label.font = .systemFont(ofSize: 24, weight: .medium)
        label.textColor = .white
        label.alignment = .center
        label.maximumNumberOfLines = 0
        panel.contentView?.addSubview(label)
    }

    func show(_ text: String, index: Int, receivedNS: UInt64) {
        guard let screen = NSScreen.main?.visibleFrame else { return }
        let width = min(980, screen.width * 0.82)
        label.stringValue = text
        label.preferredMaxLayoutWidth = width - 40
        let height = ceil(label.fittingSize.height)
        panel.setFrame(NSRect(x: screen.midX - width/2, y: screen.minY + 70,
                              width: width, height: height + 24), display: true)
        label.frame = NSRect(x: 20, y: 12, width: width - 40, height: height)
        panel.orderFrontRegardless()
        if timingEnabled && !text.isEmpty {
            let submitted = DispatchTime.now().uptimeNanoseconds
            report(["event": "overlay", "index": index, "received_ns": receivedNS,
                    "submitted_ns": submitted, "visible": panel.isVisible])
        }
        expiry?.invalidate()
        expiry = Timer.scheduledTimer(withTimeInterval: 5, repeats: false) { [weak self] _ in
            DispatchQueue.main.async { self?.panel.orderOut(nil) }
        }
    }
}

#if !VOXORA_TIMING_TESTS
@main
#endif
struct VoxoraMac {
    @MainActor
    static func main() {
        let args = CommandLine.arguments
        switch args.dropFirst().first {
        case "capture" where args.count <= 3:
            Task {
                do {
                    let sink = AudioSink()
                    let stream = try await beginCapture(bundle: args.count == 3 ? args[2] : nil, sink: sink)
                    FileHandle.standardError.write(Data("voxora-mac: capture ready. Press Control-C to stop.\n".utf8))
                    // The CLI owns this process. EOF on its control pipe stops capture.
                    await Task.detached { while readLine() != nil {} }.value
                    try await stream.stopCapture()
                    withExtendedLifetime(sink) {
                        if timingEnabled { metrics.async { exit(0) } }
                        else { exit(0) }
                    }
                } catch {
                    fail(error.localizedDescription)
                }
            }
            RunLoop.main.run()
        case "overlay" where args.count == 2:
            let app = NSApplication.shared
            app.setActivationPolicy(.accessory)
            let panel = SubtitlePanel()
            DispatchQueue.global().async {
                var index = 0
                while let text = readLine() {
                    let received = timingEnabled ? DispatchTime.now().uptimeNanoseconds : 0
                    if !text.isEmpty { index += 1 }
                    DispatchQueue.main.async { [index] in
                        panel.show(text, index: index, receivedNS: received)
                    }
                }
                DispatchQueue.main.async {
                    if timingEnabled {
                        metrics.async { DispatchQueue.main.async { NSApplication.shared.terminate(nil) } }
                    } else {
                        NSApplication.shared.terminate(nil)
                    }
                }
            }
            app.run()
        default:
            fail("usage: voxora-mac capture [bundle-id] | overlay")
        }
    }
}
