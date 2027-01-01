import Combine
import Foundation

@MainActor
final class LiveSession: ObservableObject {
    enum Phase { case idle, starting, running, stopping, failed }

    struct Caption: Identifiable {
        let id = UUID()
        var source: String
        var target: String
        let startMS: Int
    }

    struct BatchMetric: Decodable {
        let index, cues, dropped: Int
        let wait_ms, total_ms, vad_ms, first_ms, other_ms: Double?
        let onset_to_first_ms, cumulative_asr_ms, draft_mt_ms: Double?
        let joined: Bool?
        let queue_ms, prep_ms, asr_setup_ms, asr_decode_ms, mt_ms, output_ms: Double
    }

    struct CaptureMetric: Decodable {
        let capture_ms: Double?
        let pcm_ms: Double
    }

    private enum Metric: Decodable {
        case batch(BatchMetric), capture(CaptureMetric), overlay(Double), ignored
        case signal(String)

        private enum Key: String, CodingKey { case event, state, received_ns, submitted_ns }

        init(from decoder: Decoder) throws {
            let fields = try decoder.container(keyedBy: Key.self)
            switch try fields.decode(String.self, forKey: .event) {
            case "batch":
                self = .batch(try BatchMetric(from: decoder))
            case "capture":
                self = .capture(try CaptureMetric(from: decoder))
            case "signal":
                self = .signal(try fields.decode(String.self, forKey: .state))
            case "overlay":
                let start = try fields.decode(UInt64.self, forKey: .received_ns)
                let end = try fields.decode(UInt64.self, forKey: .submitted_ns)
                self = end >= start ? .overlay(Double(end - start) / 1e6) : .ignored
            default:
                self = .ignored
            }
        }
    }

    private struct Record: Decodable {
        let replace_previous: Bool?
        let source_text: String?
        let target_text: String
        let start_ms: Int
    }

    @Published private(set) var phase: Phase = .idle
    @Published private(set) var message = "选择要翻译的应用"
    @Published private(set) var captions: [Caption] = []
    @Published private(set) var metrics: [BatchMetric] = []
    @Published private(set) var captureMetric: CaptureMetric?
    @Published private(set) var overlayMS: Double?
    @Published private(set) var fileJob: FileJob?
    @Published private(set) var fileResult: FileJob?
    @Published private(set) var fileNotice: (text: String, error: Bool)?
    private var process: Process?
    private var diagnostic = ""
    private var transcribing = false

    var latencySummary: (count: Int, p50: Double, p95: Double)? {
        let times = metrics.compactMap(\.total_ms).sorted()
        guard !times.isEmpty else { return nil }
        func percentile(_ fraction: Double) -> Double {
            let position = Double(times.count - 1) * fraction
            let lower = Int(position), upper = Int(ceil(position))
            return times[lower] + (times[upper] - times[lower]) * (position - Double(lower))
        }
        return (times.count, percentile(0.50), percentile(0.95))
    }

    func clear() {
        captions.removeAll()
        metrics.removeAll()
        captureMetric = nil
        overlayMS = nil
    }

    func start(bundleID: String, source: String, target: String,
               bilingual: Bool, overlay: Bool, threshold: Int, context: Bool = true,
               lowLatency: Bool = false, appearance: CaptionAppearance = .init(),
               useQwen: Bool = false, glossary: URL? = nil) {
        guard process == nil else { return }
        guard !bundleID.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            phase = .failed
            message = "请先选择音频来源"
            return
        }
        var args = ["--app", bundleID, "--source", source, "--target", target,
                    "--asr-device", "mps", "--threshold", String(threshold)]
        if context && source != target { args.append("--context") }
        if lowLatency { args.append("--low-latency") }
        if bilingual { args.append("--bilingual") }
        if overlay { args.append("--overlay") }
        if let glossary, source != target { args += ["--glossary", glossary.path] }
        transcribing = source == target
        var settings = appearance
        settings.bilingual = bilingual && !transcribing
        launch(args, appearance: overlay ? settings : nil, useQwen: useQwen)
    }

    func selectFile() { fileNotice = nil }

    func startFile(input: URL, source: String, target: String, bilingual: Bool, context: Bool,
                   smart: Bool, glossary: URL? = nil) {
        guard process == nil else { return }
        fileNotice = nil
        do {
            let job = try FileJob(input: input, source: source, target: target, bilingual: bilingual,
                                  context: context, smart: smart, glossary: glossary)
            fileJob = job
            launch(job.arguments)
        } catch {
            fileNotice = ("无法创建临时字幕。\(error.localizedDescription)", true)
        }
    }

    func exportFile(to url: URL) {
        guard fileResult != nil, process == nil else { return }
        do {
            try fileResult?.export(to: url)
            fileNotice = ("已导出 \(url.lastPathComponent)", false)
        } catch CocoaError.fileWriteFileExists {
            fileNotice = ("目标文件已存在，请使用新的文件名。", true)
        } catch {
            fileNotice = ("导出失败。\(error.localizedDescription)", true)
        }
    }

    private func launchFailed(_ text: String) {
        if let job = fileJob {
            job.discard()
            fileJob = nil
            fileNotice = (text, true)
        } else {
            phase = .failed
            message = text
        }
    }

    // Live capture and file generation share a single child and its cancellation path.
    private func launch(_ args: [String], appearance: CaptionAppearance? = nil, useQwen: Bool = false) {
        var environment = liveEnvironment()
        if !useQwen {
            environment.removeValue(forKey: "VOXORA_TRIAL_QWEN")
            environment.removeValue(forKey: "VOXORA_TRIAL_SITE")
        }
        do {
            try appearance?.configure(&environment)
        } catch {
            launchFailed("无法读取字幕外观，请恢复默认设置。")
            return
        }
        guard let executable = environment["VOXORA_LIVE"] else {
            launchFailed("缺少本地引擎路径，请重新构建 Voxora Live。")
            return
        }
        let child = Process()
        child.environment = environment
        child.executableURL = URL(fileURLWithPath: executable)
        child.arguments = args
        let output = Pipe(), errors = Pipe()
        child.standardInput = FileHandle.nullDevice
        child.standardOutput = output
        child.standardError = errors
        do {
            try child.run()
        } catch {
            launchFailed("无法启动翻译引擎。请检查 VOXORA_LIVE 和运行环境。")
            return
        }
        process = child
        phase = .starting
        message = "正在加载本地模型"
        diagnostic = ""
        if fileJob == nil { clear() }

        // Drain both pipes concurrently. Finish after the last complete caption and
        // diagnostic have reached the main queue, even if the process exits first.
        let group = DispatchGroup()
        for (pipe, isError) in [(output, false), (errors, true)] {
            DispatchQueue.global().async(group: group) { [weak self] in
                var pending = Data()
                let file = pipe.fileHandleForReading
                while true {
                    let chunk = file.availableData
                    if chunk.isEmpty {
                        if pending.isEmpty { break }
                        pending.append(10)
                    } else {
                        pending.append(chunk)
                    }
                    while let eol = pending.firstIndex(of: 10) {
                        let line = pending.prefix(upTo: eol)
                        pending.removeSubrange(...eol)
                        guard !line.isEmpty else { continue }
                        DispatchQueue.main.async { [weak self] in
                            guard let self, self.process === child, self.phase != .stopping else { return }
                            self.receive(line, isError: isError)
                        }
                    }
                }
            }
        }
        DispatchQueue.global().async(group: group) { child.waitUntilExit() }
        group.notify(queue: .main) { [weak self] in
            guard let self, self.process === child else { return }
            self.process = nil
            if let job = self.fileJob {
                self.finishFile(job, status: child.terminationStatus)
            } else if self.phase == .stopping || child.terminationStatus == 0 {
                self.phase = .idle
                self.message = "翻译已停止"
            } else {
                self.phase = .failed
                self.message = self.diagnostic.isEmpty
                    ? "翻译引擎异常退出（\(child.terminationStatus)）"
                    : "翻译中断。\(self.diagnostic)"
            }
        }
    }

    private func finishFile(_ job: FileJob, status: Int32) {
        defer {
            fileJob = nil
            phase = .idle
        }
        if phase == .stopping {
            if fileNotice == nil { fileNotice = ("已取消生成", false) }
        } else if status != 0 {
            fileNotice = (diagnostic.isEmpty ? "生成失败（\(status)）" : diagnostic, true)
        } else if !job.complete {
            fileNotice = ("字幕未生成完整，请重新生成。", true)
        } else {
            fileResult?.discard()
            fileResult = job
            return
        }
        job.discard()
    }

    private func receive(_ line: Data, isError: Bool) {
        if isError {
            // Ignore unrelated or malformed metric events without masking actual diagnostics.
            let prefix = "voxora-metrics: ".utf8
            if line.starts(with: prefix) {
                guard fileJob == nil, let metric = try? JSONDecoder().decode(
                    Metric.self, from: line.dropFirst(prefix.count)
                ) else { return }
                switch metric {
                case .batch(let batch):
                    guard batch.cues > 0 else { return }
                    if metrics.count == 100 { metrics.removeFirst() }
                    metrics.append(batch)
                case .capture(let latest):
                    captureMetric = latest
                case .overlay(let elapsed):
                    overlayMS = elapsed
                case .signal(let state):
                    // Never supersede capture permissions, errors or a real caption.
                    guard phase == .running, captions.isEmpty else { return }
                    switch state {
                    case "no_pcm": message = "尚未收到音频数据，请确认所选应用正在播放"
                    case "silent": message = "所选应用传入的是静音，请检查播放状态和音源"
                    case "quiet": message = "输入音量低于识别门限，请检查所选应用的声音"
                    case "audio": message = "已收到声音，暂未生成字幕"
                    case "listening": message = "正在监听所选应用"
                    default: break
                    }
                case .ignored:
                    break
                }
                return
            }
            let text = String(decoding: line, as: UTF8.self)
            if fileJob != nil {
                if text.hasPrefix("voxora-live:") || !diagnostic.hasPrefix("voxora-live:") {
                    diagnostic = String(text.prefix(240))
                }
            } else if text.hasPrefix("voxora-mac: capture ready") {
                phase = .running
                message = "正在监听所选应用"
            } else if text.hasPrefix("voxora-live: skipping backlog") {
                message = "翻译速度落后，已跳过积压的片段"
            } else if !diagnostic.hasPrefix("voxora-mac:") {
                diagnostic = String(text.prefix(240))
            }
            return
        }
        do {
            if fileJob != nil {
                try fileJob?.receive(line)
                phase = .running
                return
            }
            let record = try JSONDecoder().decode(Record.self, from: line)
            let source = record.source_text ?? ""
            let original = source == record.target_text ? "" : source
            if record.replace_previous == true, captions.last?.startMS == record.start_ms {
                let last = captions.count - 1
                captions[last].source = original
                captions[last].target = record.target_text
            } else {
                captions.append(Caption(source: original, target: record.target_text, startMS: record.start_ms))
                if captions.count > 50 { captions.removeFirst() }
            }
            message = transcribing ? "正在转写" : "正在翻译"
        } catch {
            message = "无法解析字幕，请检查 Voxora Live 版本"
            if fileJob != nil {
                fileNotice = (message, true)
                stop()
            }
        }
    }

    func stop() {
        guard let child = process, phase != .stopping else { return }
        phase = .stopping
        message = "正在停止"
        // The CLI handles Ctrl-C and closes the capture and overlay control pipes.
        if child.isRunning { child.interrupt() }
        DispatchQueue.main.asyncAfter(deadline: .now() + 3) {
            if child.isRunning { child.terminate() }
        }
    }

    func shutdown() {
        defer {
            fileJob?.discard()
            fileResult?.discard()
            fileJob = nil
            fileResult = nil
        }
        guard let child = process else { return }
        stop()
        let limit = ProcessInfo.processInfo.systemUptime + 1.5
        while child.isRunning && ProcessInfo.processInfo.systemUptime < limit {
            Thread.sleep(forTimeInterval: 0.02)
        }
        if child.isRunning { child.terminate() }
        process = nil
        phase = .idle
        message = "翻译已停止"
    }
}
