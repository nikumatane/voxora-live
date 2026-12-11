import Foundation

// The test executable acts as the models CLI, without network or local weights.
@main
struct ModelStoreTests {
    private static func mockCLI(_ args: [String]) {
        guard args.count >= 4, args[0] == "models", args[2...3] == ["--client", "live"],
              let mode = ProcessInfo.processInfo.environment["VOXORA_MODEL_TEST"] else { exit(2) }
        if args[1] == "install" {
            guard args.suffix(4) == ["--profile", "base", "--host", "modelscope"] else { exit(3) }
            signal(SIGINT, SIG_DFL)
            FileHandle.standardOutput.write(Data("{\"file\":\"asr\",\"done\":1,\"total\":2}\n".utf8))
            if mode == "pending" { sleep(10) }
            if mode == "failed" {
                FileHandle.standardError.write(Data("SHA256 mismatch".utf8))
                exit(1)
            }
            print(#"{"file":"asr","done":2,"total":2}"#)
            return
        }

        let selected = args[1] == "list" ? "small" : args.last!
        print("""
        {"selected":"\(selected)","translation":"MT","directory":"/mock","profiles":[\
        {"id":"base","name":"Base","installed":\(selected == "base"),"bytes":2,"missing_bytes":1},\
        {"id":"small","name":"Small","installed":true,"bytes":3,"missing_bytes":0},\
        {"id":"medium","name":"Whisper Medium","installed":true,"bytes":4,"missing_bytes":0}]}
        """)
    }

    @MainActor
    static func main() async {
        if CommandLine.arguments.count > 1 {
            mockCLI(Array(CommandLine.arguments.dropFirst()))
            return
        }
        setenv("VOXORA_LIVE", Bundle.main.executableURL!.path, 1)
        setenv("VOXORA_MODEL_TEST", "failed", 1)
        let models = ModelStore()
        func waitFor(_ done: () -> Bool) async {
            for _ in 0..<300 {
                if done() { return }
                try? await Task.sleep(nanoseconds: 10_000_000)
            }
            models.cancel()
            fatalError("Timed out: \(models.message)")
        }

        models.refresh()
        await waitFor { !models.busy }
        let profiles = models.catalog!.profiles
        precondition(profiles.map(\.id) == ["base", "small", "medium"])
        precondition(profiles[1].summary.contains("默认") && profiles[2].summary.contains("准确度"))
        let base = models.catalog!.profiles[0]
        models.activate(base, host: "modelscope")
        await waitFor { !models.busy }
        precondition(models.failed && models.message.contains("SHA256 mismatch"))
        precondition(models.catalog?.selected == "small")

        setenv("VOXORA_MODEL_TEST", "pending", 1)
        models.activate(base, host: "modelscope")
        await waitFor { models.progress == 0.5 }
        models.cancel()
        await waitFor { !models.busy }
        precondition(!models.failed && models.catalog?.selected == "small")

        setenv("VOXORA_MODEL_TEST", "success", 1)
        models.activate(base, host: "modelscope")
        await waitFor { !models.busy }
        precondition(!models.failed && models.catalog?.selected == "base")
        models.activate(models.catalog!.profiles[1], host: "huggingface")
        await waitFor { !models.busy }
        precondition(!models.failed && models.catalog?.selected == "small")
        models.activate(profiles[2], host: "huggingface")
        await waitFor { !models.busy }
        precondition(!models.failed && models.catalog?.selected == "medium")
        print("ModelStore tests passed")
    }
}
