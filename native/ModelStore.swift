import Combine
import Foundation

func liveEnvironment() -> [String: String] {
    var environment = ProcessInfo.processInfo.environment
    if let settings = Bundle.main.object(forInfoDictionaryKey: "VoxoraPaths") as? [String: String] {
        environment.merge(settings) { _, bundled in bundled }
        // An app launched from a shell must still use the model selected in its UI.
        environment["VOXORA_ASR"] = nil
        environment["VOXORA_MT"] = nil
        environment["VOXORA_MAC"] = Bundle.main.url(forAuxiliaryExecutable: "voxora-mac")?.path
    }
    environment["HF_HUB_OFFLINE"] = "1"
    return environment
}

@MainActor
final class ModelStore: ObservableObject {
    struct Profile: Decodable, Identifiable {
        let id, name: String
        let installed: Bool
        let bytes, missing_bytes: Int

        var summary: String {
            switch id {
            case "base": return "轻量 · 占用更少空间"
            case "small": return "默认 · 兼顾速度与精度"
            case "medium": return "进阶 · 优先识别准确度"
            default: return "本地语音识别"
            }
        }
    }

    struct Catalog: Decodable {
        let selected: String
        let profiles: [Profile]
        let translation, directory: String
    }

    private struct Transfer: Decodable {
        let file: String
        let done, total: Int
    }

    @Published private(set) var catalog: Catalog?
    @Published private(set) var busy = false
    @Published private(set) var progress: Double?
    @Published private(set) var message = ""
    @Published private(set) var failed = false

    private var process: Process?
    private var cancelled = false

    func refresh() {
        guard !busy else { return }
        run("list")
    }

    func activate(_ profile: Profile, host: String) {
        guard !busy else { return }
        if profile.installed {
            run("select", profile: profile)
        } else {
            run("install", profile: profile, host: host)
        }
    }

    func cancel() {
        guard busy, !cancelled else { return }
        cancelled = true
        message = "正在取消"
        if let process, process.isRunning { process.interrupt() }
    }

    private func finish(_ text: String, error: Bool = false) {
        process = nil
        busy = false
        progress = nil
        message = text
        failed = error
    }

    private func run(_ command: String, profile: Profile? = nil, host: String? = nil) {
        let environment = liveEnvironment()
        guard let executable = environment["VOXORA_LIVE"] else {
            finish("缺少本地引擎路径，请重新构建 Voxora Live。", error: true)
            return
        }
        let child = Process()
        child.environment = environment
        child.executableURL = URL(fileURLWithPath: executable)
        var args = ["models", command, "--client", "live"]
        if let profile { args += ["--profile", profile.id] }
        if let host { args += ["--host", host] }
        child.arguments = args
        child.standardInput = FileHandle.nullDevice
        let output = Pipe()
        child.standardOutput = output
        child.standardError = output
        do {
            try child.run()
        } catch {
            finish("无法启动模型管理工具。请检查本地运行环境。", error: true)
            return
        }

        process = child
        busy = true
        cancelled = false
        failed = false
        progress = nil
        message = command == "list" ? "正在查看本地模型" : "正在校验模型"
        Task {
            var result: Catalog?
            var diagnostic = ""
            let decoder = JSONDecoder()
            do {
                for try await line in output.fileHandleForReading.bytes.lines {
                    if cancelled && command == "install" { continue }
                    let data = Data(line.utf8)
                    if command == "install", let update = try? decoder.decode(Transfer.self, from: data),
                       update.total > 0, (0...update.total).contains(update.done) {
                        progress = Double(update.done) / Double(update.total)
                        message = "正在下载或校验 \(update.file)"
                    } else if let response = try? decoder.decode(Catalog.self, from: data) {
                        result = response
                    } else {
                        diagnostic = String(line.prefix(240))
                    }
                }
            } catch {
                diagnostic = error.localizedDescription
                if child.isRunning { child.interrupt() }
            }
            await Task.detached { child.waitUntilExit() }.value
            // A preference may have been committed just before the user cancelled.
            if child.terminationStatus == 0, command != "install", let result {
                catalog = result
                finish(profile.map { "已启用 \($0.name)" } ?? "")
            } else if cancelled {
                finish("操作已取消")
            } else if child.terminationStatus != 0 {
                finish(diagnostic.isEmpty ? "模型操作失败（\(child.terminationStatus)）" : diagnostic, error: true)
            } else if command == "install", progress == 1, let profile {
                run("select", profile: profile)
            } else {
                finish("无法读取模型状态，请检查本地引擎版本。", error: true)
            }
        }
    }
}
