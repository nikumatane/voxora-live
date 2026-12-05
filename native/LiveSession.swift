import Combine
import Foundation

@MainActor
final class LiveSession: ObservableObject {
    enum Phase { case idle, starting, running, stopping, failed }

    struct Caption: Identifiable {
        let id = UUID()
        let source: String
        let target: String
        let startMS: Int
    }

    private struct Record: Decodable {
        let source_text: String?
        let target_text: String
        let start_ms: Int
    }

    @Published private(set) var phase: Phase = .idle
    @Published private(set) var message = "选择要翻译的应用"
    @Published private(set) var captions: [Caption] = []
    private var process: Process?
    private var diagnostic = ""

    func clear() { captions.removeAll() }

    func start(bundleID: String, source: String, target: String,
               bilingual: Bool, overlay: Bool, threshold: Int) {
        guard process == nil else { return }
        guard !bundleID.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            phase = .failed
            message = "请先选择音频来源"
            return
        }
        var environment = ProcessInfo.processInfo.environment
        if let settings = Bundle.main.object(forInfoDictionaryKey: "VoxoraPaths") as? [String: String] {
            environment.merge(settings) { _, bundled in bundled }
            environment["VOXORA_MAC"] = Bundle.main.url(forAuxiliaryExecutable: "voxora-mac")?.path
        }
        environment["HF_HUB_OFFLINE"] = "1"
        guard let executable = environment["VOXORA_LIVE"] else {
            phase = .failed
            message = "缺少本地引擎路径，请重新构建 Voxora Live。"
            return
        }
        let child = Process()
        child.environment = environment
        child.executableURL = URL(fileURLWithPath: executable)
        var args = ["--app", bundleID, "--source", source, "--target", target,
                    "--asr-device", "mps", "--context", "--threshold", String(threshold)]
        if bilingual { args.append("--bilingual") }
        if overlay { args.append("--overlay") }
        child.arguments = args
        let output = Pipe(), errors = Pipe()
        child.standardInput = FileHandle.nullDevice
        child.standardOutput = output
        child.standardError = errors
        do {
            try child.run()
        } catch {
            phase = .failed
            message = "无法启动翻译引擎。请检查 VOXORA_LIVE 和运行环境。"
            return
        }
        process = child
        phase = .starting
        message = "正在加载本地模型"
        diagnostic = ""
        clear()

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
            if self.phase == .stopping || child.terminationStatus == 0 {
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

    private func receive(_ line: Data, isError: Bool) {
        if isError {
            let text = String(decoding: line, as: UTF8.self)
            if text.hasPrefix("voxora-mac: capture ready") {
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
            let record = try JSONDecoder().decode(Record.self, from: line)
            captions.append(Caption(source: record.source_text ?? "", target: record.target_text,
                                    startMS: record.start_ms))
            if captions.count > 50 { captions.removeFirst() }
            message = "正在翻译"
        } catch {
            message = "无法解析字幕，请检查 Voxora Live 版本"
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
