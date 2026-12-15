import AppKit
import SwiftUI

@main
@MainActor
final class VoxoraLive: NSObject, NSApplicationDelegate, NSWindowDelegate {
    private let session = LiveSession()
    private let options = LiveOptions()
    private let models = ModelStore()
    private var window: NSWindow!

    static func main() {
        let app = NSApplication.shared
        let delegate = VoxoraLive()
        app.setActivationPolicy(.regular)
        app.delegate = delegate
        withExtendedLifetime(delegate) { app.run() }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let languages: CaptionLanguages
        do {
            languages = try CaptionLanguages.bundled()
        } catch {
            let alert = NSAlert()
            alert.messageText = "字幕语言列表缺失或损坏"
            alert.informativeText = "请更新 Voxora Core 并重新构建 Voxora Live。"
            alert.runModal()
            NSApp.terminate(nil)
            return
        }
        let menu = NSMenu()
        let app = NSMenu()
        app.addItem(withTitle: "检查录屏与系统录音权限…",
                    action: #selector(checkCaptureAccess), keyEquivalent: "").target = self
        app.addItem(.separator())
        app.addItem(withTitle: "隐藏 Voxora Live", action: #selector(NSApp.hide(_:)), keyEquivalent: "h")
        app.addItem(withTitle: "退出 Voxora Live", action: #selector(NSApp.terminate(_:)), keyEquivalent: "q")
        let edit = NSMenu(title: "编辑")
        edit.addItem(withTitle: "复制", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        let windows = NSMenu(title: "窗口")
        windows.addItem(withTitle: "最小化", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        windows.addItem(withTitle: "关闭", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        for submenu in [app, edit, windows] {
            menu.addItem(withTitle: submenu.title, action: nil, keyEquivalent: "").submenu = submenu
        }
        NSApp.mainMenu = menu
        NSApp.windowsMenu = windows

        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 570, height: 625),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                          backing: .buffered, defer: false)
        window.title = "Voxora Live"
        window.delegate = self
        window.titlebarAppearsTransparent = true
        window.titleVisibility = .hidden
        window.isReleasedWhenClosed = false
        window.contentView = NSHostingView(rootView: LiveControl(options: options, session: session,
                                                                 models: models, languages: languages))
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        if CommandLine.arguments.contains("--request-capture-access") {
            DispatchQueue.main.async {
                let allowed = self.requestCaptureAccess()
                FileHandle.standardOutput.write(Data("Voxora Live capture access: \(allowed ? "granted" : "unconfirmed")\n".utf8))
            }
        }
    }

    // Only on explicit request. Opening a file never requires capture access.
    private func requestCaptureAccess() -> Bool {
        CGPreflightScreenCaptureAccess() || CGRequestScreenCaptureAccess()
    }

    @objc private func checkCaptureAccess() {
        let allowed = requestCaptureAccess()
        let alert = NSAlert()
        alert.messageText = allowed ? "已允许录屏与系统录音" : "尚未确认录屏与系统录音权限"
        alert.informativeText = allowed
            ? "实时字幕只接收所选应用的声音。检查权限不会启动采集。"
            : "请在系统设置的「隐私与安全性」中找到「录屏与系统录音」，允许 Voxora Live 后按系统提示重新打开应用。"
        alert.beginSheetModal(for: window)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        guard session.fileResult?.exported == false else { return true }
        // Route the red close button and Quit through the same decision.
        NSApp.terminate(nil)
        return false
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard let result = session.fileResult, !result.exported else { return .terminateNow }
        let alert = NSAlert()
        alert.messageText = "字幕尚未导出"
        alert.informativeText = "退出将清除「\(result.input.lastPathComponent)」的临时字幕。"
        alert.addButton(withTitle: "返回窗口")
        alert.addButton(withTitle: "放弃并退出").hasDestructiveAction = true
        if alert.runModal() == .alertSecondButtonReturn { return .terminateNow }
        window.makeKeyAndOrderFront(nil)
        return .terminateCancel
    }

    func applicationWillTerminate(_ notification: Notification) {
        models.cancel()
        session.shutdown()
    }
}
