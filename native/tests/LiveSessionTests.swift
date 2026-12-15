import Foundation

// This executable doubles as the CLI, so the tests never launch an audio helper.
@main
struct LiveSessionTests {
    private static func mockCLI(_ args: [String]) {
        let error = FileHandle.standardError
        guard args.count >= 2, args.first == "--app", !args.contains("--system") else { exit(2) }
        let expectContext = !["test.no-context", "test.transcribe"].contains(args[1])
        guard args.contains("--context") == expectContext else {
            error.write(Data("Unexpected --context flag for \(args[1])\n".utf8))
            exit(3)
        }
        guard args.contains("--low-latency") == (args[1] == "test.low-latency") else {
            error.write(Data("Unexpected --low-latency flag for \(args[1])\n".utf8))
            exit(4)
        }
        if args[1] == "test.missing" {
            error.write(Data("voxora-mac: App not found\nvoxora-live: capture stopped".utf8))
            exit(1)
        }
        error.write(Data("voxora-mac: capture ready\n".utf8))
        // Exceed the pipe buffer to exercise concurrent stdout and stderr reads.
        error.write(Data((String(repeating: "x", count: 100_000) + "\n").utf8))
        let original = args[1] == "test.transcribe" ? "你好" : "Hello"
        for i in 0...50 {
            let source = args.contains("--bilingual") ? #","source_text":"\#(original)""# : ""
            let line = #"{"start_ms":\#(i),"target_text":"你好"\#(source)}"#
            FileHandle.standardOutput.write(Data((line + "\n").utf8))
        }
        signal(SIGINT, SIG_DFL)
        sleep(10)
    }

    @MainActor
    static func main() async {
        if CommandLine.arguments.count > 1 {
            mockCLI(Array(CommandLine.arguments.dropFirst()))
            return
        }
        let path = Bundle.main.executableURL!.path
        setenv("VOXORA_LIVE", path, 1)
        precondition(ProcessInfo.processInfo.environment["VOXORA_LIVE"] == path)
        let session = LiveSession()
        defer { session.shutdown() }

        func start(_ app: String, bilingual: Bool = true) {
            session.start(bundleID: app, source: "en", target: "zh",
                          bilingual: bilingual, overlay: false, threshold: 45)
        }
        func expect(_ phase: LiveSession.Phase, rows: Bool = false) async {
            for _ in 0..<500 {
                if session.phase == phase && (!rows || session.captions.last?.startMS == 50) { return }
                try? await Task.sleep(nanoseconds: 10_000_000)
            }
            session.shutdown()
            fatalError("Timed out waiting for \(phase)")
        }

        start(" ")
        precondition(session.phase == .failed)
        start("test.missing")
        await expect(.failed)
        precondition(session.message.contains("App not found"))

        start("test.bilingual")
        precondition(session.phase == .starting)
        await expect(.running, rows: true)
        precondition(session.captions.count == 50 && session.captions.first?.startMS == 1)
        precondition(session.captions.last?.source == "Hello" && session.captions.last?.target == "你好")
        session.clear()
        precondition(session.captions.isEmpty)
        session.stop()
        precondition(session.phase == .stopping)
        await expect(.idle)

        session.start(bundleID: "test.low-latency", source: "en", target: "zh",
                      bilingual: true, overlay: false, threshold: 45, lowLatency: true)
        await expect(.running, rows: true)
        session.stop()
        await expect(.idle)

        session.start(bundleID: "test.no-context", source: "en", target: "ja",
                      bilingual: true, overlay: false, threshold: 45, context: false)
        await expect(.running, rows: true)
        session.stop()
        await expect(.idle)

        session.start(bundleID: "test.transcribe", source: "zh", target: "zh",
                      bilingual: true, overlay: false, threshold: 45)
        await expect(.running, rows: true)
        precondition(session.captions.last?.source == "" && session.captions.last?.target == "你好")
        precondition(session.message == "正在转写")
        session.stop()
        await expect(.idle)

        start("test.single", bilingual: false)
        await expect(.running, rows: true)
        precondition(session.captions.last?.source == "")
        session.shutdown()
        precondition(session.phase == .idle)
        print("LiveSession tests passed")
    }
}
