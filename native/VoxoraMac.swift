// Audio enters via ScreenCaptureKit only in the capture subcommand.
import AppKit
import ScreenCaptureKit

private func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data(("voxora-mac: " + message + "\n").utf8))
    exit(1)
}

private final class AudioSink: NSObject, SCStreamOutput, SCStreamDelegate {
    func stream(_ stream: SCStream, didStopWithError error: Error) {
        fail(error.localizedDescription)
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sample: CMSampleBuffer,
                of type: SCStreamOutputType) {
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
            try sample.withAudioBufferList { buffers, _ in
                guard let audio = buffers.first, let bytes = audio.mData else { return }
                let floats = UnsafeBufferPointer(
                    start: bytes.assumingMemoryBound(to: Float.self),
                    count: Int(audio.mDataByteSize) / MemoryLayout<Float>.size)
                let pcm = floats.map { Int16(max(-32768, min(32767, $0 * 32768))).littleEndian }
                try pcm.withUnsafeBytes { try FileHandle.standardOutput.write(contentsOf: Data($0)) }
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

    func show(_ text: String) {
        guard let screen = NSScreen.main?.visibleFrame else { return }
        let width = min(980, screen.width * 0.82)
        label.stringValue = text
        label.preferredMaxLayoutWidth = width - 40
        let height = ceil(label.fittingSize.height)
        panel.setFrame(NSRect(x: screen.midX - width/2, y: screen.minY + 70,
                              width: width, height: height + 24), display: true)
        label.frame = NSRect(x: 20, y: 12, width: width - 40, height: height)
        panel.orderFrontRegardless()
        expiry?.invalidate()
        expiry = Timer.scheduledTimer(withTimeInterval: 5, repeats: false) { [weak self] _ in
            DispatchQueue.main.async { self?.panel.orderOut(nil) }
        }
    }
}

@main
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
                    withExtendedLifetime(sink) { exit(0) }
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
                while let text = readLine() {
                    DispatchQueue.main.async { panel.show(text) }
                }
                DispatchQueue.main.async { NSApplication.shared.terminate(nil) }
            }
            app.run()
        default:
            fail("usage: voxora-mac capture [bundle-id] | overlay")
        }
    }
}
