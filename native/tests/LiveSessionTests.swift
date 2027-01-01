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
        if args[1] == "test.no-context" {
            precondition(args.suffix(2) == ["--glossary", "/tmp/AI 术语.json"])
        } else {
            precondition(!args.contains("--glossary"))
        }
        if args[1] == "test.missing" {
            error.write(Data("voxora-mac: App not found\nvoxora-live: capture stopped".utf8))
            exit(1)
        }
        func metric(_ n: Int, cues: Int = 1, measured: Bool = true, event: String = "batch") {
            let ms = measured ? String(n) : "null"
            let json = """
            {"event":"\(event)","index":\(n),"cues":\(cues),"wait_ms":\(ms),"queue_ms":0.2,\
            "prep_ms":0.1,"asr_setup_ms":1,"asr_decode_ms":2,"mt_ms":3,"output_ms":0.1,\
            "total_ms":\(ms),"first_ms":\(ms),"other_ms":0.7,"vad_ms":null,"dropped":2}
            """
            error.write(Data("voxora-metrics: \(json)\n".utf8))
        }
        func nativeMetrics() {
            for row in [
                #"{"event":"capture","capture_ms":6.25,"pcm_ms":0.04}"#,
                #"{"event":"overlay","received_ns":1000000,"submitted_ns":3000000}"#,
                #"{"event":"overlay","received_ns":3000000,"submitted_ns":4250000}"#,
                #"{"event":"overlay","received_ns":3000000,"submitted_ns":1}"#,
            ] {
                error.write(Data("voxora-metrics: \(row)\n".utf8))
            }
        }
        if args[1].hasPrefix("test.signal-") {
            signal(SIGINT, SIG_DFL)
            error.write(Data("voxora-mac: capture ready\n".utf8))
            for state in ["quiet", String(args[1].dropFirst("test.signal-".count)), "unknown"] {
                let event = #"{"event":"signal","state":"\#(state)"}"#
                error.write(Data("voxora-metrics: \(event)\n".utf8))
            }
            nativeMetrics()
            sleep(10)
            return
        }
        if args[1] == "test.revision" {
            let env = ProcessInfo.processInfo.environment
            precondition(env["VOXORA_OVERLAY_V2"] == "1")
            precondition(CaptionAppearance.fromEnvironment(env).layout == .bubbles)
            precondition(env["VOXORA_TRIAL_QWEN"] == nil)
            let lines = """
            {"start_ms":12,"target_text":"我想谈谈"}
            {"start_ms":12,"target_text":"我想谈谈新计划","replace_previous":true}
            {"start_ms":75,"target_text":"明天见","replace_previous":true}
            """
            FileHandle.standardOutput.write(Data((lines + "\n").utf8))
            exit(0)
        }
        if args[1] == "test.metrics-failure" {
            error.write(Data("model load failed\nvoxora-metrics: bad json\n".utf8))
            metric(1, event: "summary")
            exit(1)
        }
        if args[1] == "test.metrics" {
            for n in 1...102 { metric(n) }
            metric(103, measured: false)
            metric(104, cues: 0)
            metric(105, event: "summary")
            nativeMetrics()
            error.write(Data("voxora-metrics: {\"event\":\"capture\",\"capture_ms\":null,\"pcm_ms\":0.03}\n".utf8))
            exit(0)
        }
        if args[1] == "test.bilingual" {
            nativeMetrics()
            metric(816, cues: 2)
        }
        if args[1] == "test.low-latency" { metric(1, measured: false) }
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
        start("test.metrics-failure")
        await expect(.failed)
        precondition(session.message.contains("model load failed") && session.metrics.isEmpty)

        start("test.metrics")
        await expect(.idle)
        precondition(session.metrics.count == 100 && session.metrics.first?.index == 4)
        precondition(session.metrics.last?.index == 103 && session.metrics.last?.wait_ms == nil)
        precondition(session.metrics.last?.dropped == 2 && session.metrics.last?.queue_ms == 0.2)
        precondition(session.captureMetric?.capture_ms == nil && session.captureMetric?.pcm_ms == 0.03)
        precondition(session.overlayMS == 1.25)
        let summary = session.latencySummary!
        precondition(summary.count == 99 && summary.p50 == 53 && abs(summary.p95 - 97.1) < 0.001)
        session.clear()
        precondition(session.metrics.isEmpty && session.latencySummary == nil)
        precondition(session.captureMetric == nil && session.overlayMS == nil)

        for (state, hint) in [
            ("no_pcm", "尚未收到音频数据"), ("silent", "静音"),
            ("quiet", "低于识别门限"), ("audio", "已收到声音"),
            ("listening", "正在监听所选应用"),
        ] {
            start("test.signal-" + state)
            await expect(.running)
            // A later metric on the same pipe means the status events have drained.
            for _ in 0..<500 {
                if session.captureMetric != nil { break }
                try? await Task.sleep(nanoseconds: 10_000_000)
            }
            precondition(session.captureMetric != nil && session.message.contains(hint))
            precondition(session.captions.isEmpty && session.metrics.isEmpty)
            session.stop()
            await expect(.idle)
        }

        setenv("VOXORA_TRIAL_QWEN", "/test/qwen", 1)
        var settings = CaptionAppearance()
        settings.select(.bubbles)
        session.start(bundleID: "test.revision", source: "en", target: "zh",
                      bilingual: true, overlay: true, threshold: 45, appearance: settings)
        await expect(.idle)
        precondition(session.captions.map(\.target) == ["我想谈谈新计划", "明天见"])
        unsetenv("VOXORA_TRIAL_QWEN")

        start("test.bilingual")
        precondition(session.phase == .starting)
        await expect(.running, rows: true)
        precondition(session.captions.count == 50 && session.captions.first?.startMS == 1)
        precondition(session.captions.last?.source == "Hello" && session.captions.last?.target == "你好")
        session.stop()
        precondition(session.phase == .stopping)
        await expect(.idle)
        precondition(session.metrics.count == 1 && session.latencySummary?.p95 == 816)
        precondition(session.metrics.last?.first_ms == 816 && session.metrics.last?.other_ms == 0.7)
        precondition(session.captureMetric?.capture_ms == 6.25 && session.overlayMS == 1.25)

        session.start(bundleID: "test.low-latency", source: "en", target: "zh",
                      bilingual: true, overlay: false, threshold: 45, lowLatency: true)
        await expect(.running, rows: true)
        precondition(session.metrics.count == 1 && session.latencySummary == nil)
        precondition(session.captureMetric == nil && session.overlayMS == nil)
        session.clear()
        precondition(session.captions.isEmpty && session.metrics.isEmpty)
        session.stop()
        await expect(.idle)

        let glossary = URL(fileURLWithPath: "/tmp/AI 术语.json")
        session.start(bundleID: "test.no-context", source: "en", target: "ja",
                      bilingual: true, overlay: false, threshold: 45, context: false, glossary: glossary)
        await expect(.running, rows: true)
        session.stop()
        await expect(.idle)

        session.start(bundleID: "test.transcribe", source: "zh", target: "zh",
                      bilingual: true, overlay: false, threshold: 45, glossary: glossary)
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
