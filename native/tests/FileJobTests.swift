import Foundation

// Run the real Process and pipe lifecycle against a CLI that never opens media or a model.
@main
struct FileJobTests {
    private static func engine(_ args: [String]) throws {
        func emit(_ row: String) { FileHandle.standardOutput.write(Data((row + "\n").utf8)) }
        signal(SIGINT, SIG_DFL)
        if args.first == "--app" {
            FileHandle.standardError.write(Data("voxora-mac: capture ready\n".utf8))
            sleep(10)
            return
        }
        guard args.count >= 10, args[0] == "file", args[2] == "--output",
              args[4...5] == ["--source", "en"], args[8...9] == ["--asr-device", "mps"],
              !args.contains("--app"), !args.contains("--overlay") else { exit(2) }
        let name = URL(fileURLWithPath: args[1]).deletingPathExtension().lastPathComponent
        let output = URL(fileURLWithPath: args[3])
        if name == "无时长" {
            emit(#"{"event":"start","duration_ms":null}"#)
        } else {
            emit(#"{"event":"start","duration_ms":55000}"#)
        }
        if name == "空音轨" {
            FileHandle.standardError.write(Data("voxora-live: 未识别到语音\nextra diagnostic\n".utf8))
            exit(1)
        }
        if name == "坏数据" { emit("corrupt"); return }
        if name == "双语 示例" {
            guard args[10...] == ["--context", "--smart", "--bilingual",
                                   "--glossary", "/tmp/AI 术语.json"] else { exit(3) }
        } else if name == "同语种" {
            guard args[7] == "en", args.count == 10 else { exit(4) }
        }
        let target = name == "同语种" ? "Hello" : "你好"
        var srt = ""
        for n in 0..<55 {
            let row = #"{"event":"cue","start_ms":\#(1000*n),"end_ms":\#(1000*n+900),"source_text":"Hello","target_text":"\#(target)"}"#
            emit(row)
            srt += String(format: "%d\n00:00:%02d,000 --> 00:00:%02d,900\n", n+1, n, n)
            if args.contains("--bilingual") { srt += "Hello\n" }
            srt += target + "\n\n"
        }
        try Data(srt.utf8).write(to: output, options: .withoutOverwriting)
        emit(#"{"event":"progress","processed_ms":33000}"#)
        if name == "等待" { sleep(10) }
        if name != "缺少完成事件" { emit(#"{"event":"done","count":55}"#) }
        if name == "非零退出" { exit(1) }
    }

    @MainActor
    static func main() async throws {
        if CommandLine.arguments.count > 1 {
            try engine(Array(CommandLine.arguments.dropFirst()))
            return
        }
        let executable = Bundle.main.executableURL!.path
        setenv("VOXORA_LIVE", executable, 1)
        let fm = FileManager.default
        let root = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try fm.createDirectory(at: root, withIntermediateDirectories: false)
        defer { try? fm.removeItem(at: root) }
        let session = LiveSession()
        defer { session.shutdown() }
        func begin(_ name: String, glossary: URL? = nil) {
            session.startFile(input: root.appendingPathComponent(name + ".mp4"),
                              source: "en", target: name == "同语种" ? "en" : "zh",
                              bilingual: name != "无时长", context: true, smart: name != "同语种",
                              glossary: glossary)
        }
        func wait(_ ready: () -> Bool) async {
            for _ in 0..<500 {
                if ready() { return }
                try? await Task.sleep(nanoseconds: 10_000_000)
            }
            fatalError("Timed out: \(session.fileNotice?.text ?? session.message)")
        }
        func startCapture() {
            session.start(bundleID: "test.app", source: "en", target: "zh",
                          bilingual: true, overlay: false, threshold: 45)
        }

        let glossary = URL(fileURLWithPath: "/tmp/AI 术语.json")
        begin("双语 示例", glossary: glossary)
        let first = session.fileJob!.output
        await wait { session.phase == .idle }
        let finished = session.fileResult!
        precondition(finished.complete && finished.count == 55 && finished.captions.count == 50)
        precondition(finished.captions.first?.startMS == 5000 && finished.captions.last?.source == "Hello")
        precondition(finished.suggestedName == "双语 示例.zh.bilingual.srt")
        let media = Data("source video".utf8)
        try media.write(to: finished.input)
        session.exportFile(to: finished.input)
        precondition(session.fileNotice?.error == true)
        let original = try Data(contentsOf: finished.input)
        precondition(original == media)
        let saved = root.appendingPathComponent("saved.srt")
        session.exportFile(to: saved)
        let text = try String(contentsOf: saved, encoding: .utf8)
        precondition(session.fileResult?.exported == true && text.hasPrefix("1\n") && text.contains("55\n00:"))
        try media.write(to: saved)
        session.exportFile(to: saved)
        let unchanged = try Data(contentsOf: saved)
        precondition(session.fileNotice?.error == true && unchanged == media)

        for name in ["空音轨", "缺少完成事件", "非零退出", "坏数据"] {
            begin(name)
            let partial = session.fileJob!.output
            await wait { session.fileJob == nil }
            precondition(session.fileNotice?.error == true && session.fileResult?.output == first)
            precondition(!fm.fileExists(atPath: partial.deletingLastPathComponent().path))
            if name == "空音轨" { precondition(session.fileNotice!.text.contains("未识别到语音")) }
        }

        begin("等待")
        await wait { session.fileJob?.processedMS == 33000 }
        let pending = session.fileJob!
        precondition(pending.durationMS == 55000 && pending.count == 55)
        startCapture()
        begin("双语 示例")
        precondition(session.fileJob?.output == pending.output)
        session.stop()
        await wait { session.phase == .idle }
        precondition(session.fileNotice?.text == "已取消生成" && session.fileResult?.output == first)
        precondition(!fm.fileExists(atPath: pending.output.path) && fm.fileExists(atPath: first.path))

        startCapture()
        await wait { session.phase == .running }
        begin("等待")
        precondition(session.fileJob == nil)
        session.stop()
        await wait { session.phase == .idle }
        begin("无时长")
        await wait { session.phase == .idle }
        precondition(session.fileResult?.durationMS == nil && session.fileResult?.captions.last?.source == "")
        precondition(!fm.fileExists(atPath: first.path))
        begin("同语种", glossary: glossary)
        await wait { session.phase == .idle }
        let final = session.fileResult!
        precondition(final.suggestedName == "同语种.en.srt" && final.captions.last?.target == "Hello")
        begin("等待")
        await wait { session.fileJob?.processedMS == 33000 }
        let last = session.fileJob!.output
        session.shutdown()
        precondition(!fm.fileExists(atPath: final.output.path) && !fm.fileExists(atPath: last.path))
        precondition(fm.fileExists(atPath: saved.path))
        print("FileJob tests passed")
    }
}
