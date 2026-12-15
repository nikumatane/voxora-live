import AppKit
import SwiftUI
import UniformTypeIdentifiers

@MainActor
final class LiveOptions: ObservableObject {
    struct SourceApp: Identifiable {
        let id: String
        let name: String
    }

    @Published private(set) var applications: [SourceApp] = []
    @Published var selection = ""
    @Published var source = "auto"
    @Published var target = CaptionLanguages.defaultTarget
    @Published var bilingual = true
    @Published var context = true
    @Published var overlay = true
    @Published var quiet = true
    @Published var lowLatency = false
    @Published var fileMode = false
    @Published var input: URL?
    @Published var smart = true
    @Published var fileContext = false

    func refresh(_ session: LiveSession) {
        var ids = Set<String>()
        applications = NSWorkspace.shared.runningApplications.compactMap { app -> SourceApp? in
            guard app.activationPolicy == .regular, !app.isTerminated,
                  let id = app.bundleIdentifier, id != Bundle.main.bundleIdentifier,
                  let name = app.localizedName, ids.insert(id).inserted else { return nil }
            return SourceApp(id: id, name: name)
        }.sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
        if !selection.isEmpty && !ids.contains(selection) {
            if session.fileJob == nil { session.stop() }
            selection = ""
        }
    }

    func start(_ session: LiveSession) {
        if fileMode {
            guard let input else { return }
            session.startFile(input: input, source: source, target: target, bilingual: bilingual,
                              context: fileContext, smart: smart)
            return
        }
        guard applications.contains(where: { $0.id == selection }) else { return }
        session.start(bundleID: selection, source: source, target: target,
                      bilingual: bilingual, overlay: overlay, threshold: quiet ? 45 : 180,
                      context: context, lowLatency: lowLatency)
    }
}

struct LiveControl: View {
    @ObservedObject var options: LiveOptions
    @ObservedObject var session: LiveSession
    @ObservedObject var models: ModelStore
    let languages: CaptionLanguages
    @State private var showModels = false
    @State private var confirmReplacement = false
    @State private var invalidDrop = false
    @State private var hovering = false
    private var installed: Bool { models.catalog?.current != nil }
    private var action: String { options.source == options.target ? "转写" : "翻译" }
    private var fileMode: Bool { options.fileMode }
    private var filePreview: FileJob? { session.fileJob ?? session.fileResult }
    private var captions: [LiveSession.Caption] {
        fileMode ? (filePreview?.captions ?? []) : session.captions
    }
    private var missingSource: Bool { fileMode ? options.input == nil : options.selection.isEmpty }
    private var actionTitle: String {
        if fileMode { return active ? "取消生成" : "生成字幕" }
        return active ? "停止\(action)" : "开始\(action)"
    }
    private let workspace = NSWorkspace.shared.notificationCenter
    private var active: Bool {
        session.phase == .starting || session.phase == .running || session.phase == .stopping
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(spacing: 11) {
                Image(nsImage: NSApp.applicationIconImage)
                    .resizable().frame(width: 48, height: 48)
                VStack(alignment: .leading, spacing: 3) {
                    Text("Voxora Live").font(.system(size: 21, weight: .semibold, design: .rounded))
                    Label("本机识别与翻译", systemImage: "lock.fill")
                        .font(.callout).foregroundStyle(.secondary)
                }
                Spacer()
                Button {
                    showModels = true
                } label: {
                    Label(models.catalog?.current?.name ?? "模型设置", systemImage: "shippingbox")
                        .lineLimit(1)
                }
                .disabled(active || models.busy)
                .help("选择或下载本地模型")
                Button {
                    if active {
                        session.stop()
                    } else if fileMode && session.fileResult?.exported == false {
                        confirmReplacement = true
                    } else {
                        options.start(session)
                    }
                } label: {
                    Label(actionTitle, systemImage: active ? "stop.fill" : "play.fill")
                        .frame(minWidth: 98, minHeight: 22)
                }
                .buttonStyle(.borderedProminent)
                .tint(active ? .red : .indigo)
                .controlSize(.large)
                .keyboardShortcut(.return, modifiers: .command)
                .disabled(session.phase == .stopping || (!active && (missingSource || !installed || models.busy)))
                .confirmationDialog("当前字幕尚未导出", isPresented: $confirmReplacement, titleVisibility: .visible) {
                    Button("继续生成") { options.start(session) }
                    Button("取消", role: .cancel) {}
                } message: {
                    Text("新字幕生成成功后将替换当前结果。若要保留，请先导出 SRT。")
                }
            }

            Picker("字幕模式", selection: $options.fileMode) {
                Label("实时字幕", systemImage: "waveform").tag(false)
                Label("本地文件", systemImage: "film").tag(true)
            }
            .labelsHidden().pickerStyle(.segmented).disabled(active)
            settings.disabled(active)
            preview
            if fileMode { fileStatus } else { status }
        }
        .padding(22)
        .frame(minWidth: 500, minHeight: 495)
        .background(Color(nsColor: .underPageBackgroundColor).opacity(0.45).ignoresSafeArea())
        .background(Color(nsColor: .windowBackgroundColor).ignoresSafeArea())
        .tint(.indigo)
        .onAppear {
            options.refresh(session)
            models.refresh()
        }
        .sheet(isPresented: $showModels) { ModelSettings(store: models) }
        .dropDestination(for: URL.self) { urls, _ in
            guard !active, !showModels else { return false }
            guard urls.count == 1, let url = urls.first, url.isFileURL,
                  (try? url.resourceValues(forKeys: [.isRegularFileKey]))?.isRegularFile == true else {
                invalidDrop = true
                return false
            }
            choose(url)
            return true
        } isTargeted: { hovering = $0 && !active }
        .overlay {
            if hovering {
                RoundedRectangle(cornerRadius: 12).stroke(Color.indigo, lineWidth: 3)
                    .padding(4).allowsHitTesting(false)
            }
        }
        .alert("请拖入一个本地音视频文件", isPresented: $invalidDrop) {
            Button("好", role: .cancel) {}
        }
        .onReceive(workspace.publisher(for: NSWorkspace.didLaunchApplicationNotification)) { _ in
            options.refresh(session)
        }
        .onReceive(workspace.publisher(for: NSWorkspace.didTerminateApplicationNotification)) { _ in
            options.refresh(session)
        }
    }

    private func choose(_ url: URL) {
        options.fileMode = true
        options.input = url
        session.selectFile()
    }

    private func openFile() {
        let panel = NSOpenPanel()
        panel.title = "选择音视频文件"
        panel.allowsMultipleSelection = false
        panel.canChooseDirectories = false
        if panel.runModal() == .OK, let url = panel.url { choose(url) }
    }

    private func exportFile() {
        guard let result = session.fileResult else { return }
        let panel = NSSavePanel()
        panel.title = "导出 SRT 字幕"
        panel.nameFieldStringValue = result.suggestedName
        panel.directoryURL = result.input.deletingLastPathComponent()
        panel.message = "请选择新的文件名，已有文件将保留。"
        if let type = UTType(filenameExtension: "srt") { panel.allowedContentTypes = [type] }
        if panel.runModal() == .OK, let url = panel.url { session.exportFile(to: url) }
    }

    private var settings: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(spacing: 12) {
                if fileMode {
                    Text("媒体文件").fontWeight(.medium)
                    Button(action: openFile) {
                        HStack {
                            Image(systemName: "folder")
                            Text(options.input?.lastPathComponent ?? "选择或拖入音视频文件")
                                .lineLimit(1).truncationMode(.middle)
                            Spacer()
                            Text("选择…").foregroundStyle(.indigo)
                        }.padding(.horizontal, 10).frame(height: 30)
                        .background(.quaternary.opacity(0.65), in: RoundedRectangle(cornerRadius: 8))
                    }.buttonStyle(.plain).help(options.input?.path ?? "选择本机音视频")
                } else {
                    Text("音频来源").fontWeight(.medium)
                    let apps = options.applications.map { ($0.id, $0.name) }
                    choices("音频来源", $options.selection, [("", "选择正在播放声音的应用")] + apps)
                    Button { options.refresh(session) } label: {
                        Image(systemName: "arrow.clockwise")
                    }.help("刷新应用列表").accessibilityLabel("刷新应用列表")
                }
            }
            HStack(spacing: 12) {
                Text("字幕语言").fontWeight(.medium)
                choices("原声语言", $options.source, languages.sources)
                Image(systemName: "arrow.right").foregroundStyle(.secondary)
                choices("目标语言", $options.target, languages.targets)
            }
            if !fileMode {
                HStack(spacing: 12) {
                    Text("字幕响应").fontWeight(.medium)
                    Picker("字幕响应", selection: $options.lowLatency) {
                        Text("标准").tag(false)
                        Text("低延迟").tag(true)
                    }
                    .labelsHidden().pickerStyle(.segmented).controlSize(.regular)
                    .frame(width: 145)
                    .help("低延迟模式在短暂停顿时更快出字，可能拆分连续对白。")
                    Text(options.lowLatency ? "短停顿更快出字，可能拆句" : "适合连续对白，优先保留整句")
                        .font(.callout).foregroundStyle(.secondary)
                    Spacer(minLength: 0)
                }
            }
            Divider()
            HStack(spacing: 0) {
                if options.source == options.target {
                    Text("同语种，仅转写").foregroundStyle(.secondary)
                } else {
                    Toggle("双语字幕", isOn: $options.bilingual)
                    Spacer(minLength: 6)
                    Toggle("参考前文", isOn: fileMode ? $options.fileContext : $options.context)
                        .help("翻译时参考上一句原文。遇到译文重复上一句时可以关闭。")
                }
                Spacer(minLength: 6)
                if fileMode && options.source != options.target {
                    Toggle("智能断句", isOn: $options.smart)
                        .help("翻译前合并间隔较短、语义未完的中英日片段。")
                } else if !fileMode {
                    Toggle("悬浮字幕", isOn: $options.overlay)
                    Spacer(minLength: 6)
                    Toggle("低音量模式", isOn: $options.quiet)
                        .help("提高对轻声的敏感度。背景音乐频繁触发识别时可以关闭。")
                }
            }.toggleStyle(.switch).controlSize(.small)
        }
        .controlSize(.large)
        .padding(16)
        .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(.quaternary))
    }

    private func choices(_ title: String, _ selection: Binding<String>,
                         _ values: [(String, String)]) -> some View {
        let selected = values.first { $0.0 == selection.wrappedValue }?.1 ?? "请选择"
        return Menu {
            Picker(title, selection: selection) {
                ForEach(values, id: \.0) { Text($0.1).tag($0.0) }
            }.pickerStyle(.inline).labelsHidden()
        } label: {
            HStack {
                Text(selected).lineLimit(1).foregroundStyle(.primary)
                Spacer(minLength: 6)
                Image(systemName: "chevron.up.chevron.down").font(.caption.bold()).foregroundStyle(.secondary)
            }
            .padding(.horizontal, 10).frame(height: 30)
            .background(.quaternary.opacity(0.65), in: RoundedRectangle(cornerRadius: 8))
        }
        .menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden)
        .accessibilityLabel(title).accessibilityValue(selected)
    }

    private var emptyHint: String {
        if fileMode {
            return active ? "正在准备字幕预览" : "无需播放，生成后可导出 SRT"
        }
        return active ? "识别到语音后，字幕会显示在这里" : "开始\(action)后，在这里查看字幕"
    }

    private func timestamp(_ ms: Int) -> String {
        let seconds = ms / 1000
        return seconds < 3600 ? String(format: "%02d:%02d", seconds / 60, seconds % 60)
            : String(format: "%d:%02d:%02d", seconds / 3600, seconds / 60 % 60, seconds % 60)
    }

    private var preview: some View {
        VStack(spacing: 10) {
            HStack {
                Text("字幕预览").font(.headline)
                if fileMode, let job = filePreview {
                    let previous = job.input != options.input
                    Text(previous ? "上次生成 · \(job.suggestedName)" : job.suggestedName)
                        .lineLimit(1).truncationMode(.middle)
                        .help(job.input.path).foregroundStyle(.secondary)
                    Text(job.count > 50 ? "最近 50 / \(job.count) 条" : "\(job.count) 条")
                        .font(.callout).fixedSize().foregroundStyle(.secondary)
                }
                Spacer()
                if fileMode {
                    Button(action: exportFile) {
                        Label(session.fileResult.map { $0.input != options.input } == true && !active
                              ? "导出上次结果" : "导出 SRT", systemImage: "square.and.arrow.up")
                    }.disabled(active || session.fileResult == nil)
                } else {
                    Button { session.clear() } label: {
                        Label("清空", systemImage: "trash")
                    }.buttonStyle(.borderless).disabled(captions.isEmpty)
                }
            }
            Group {
                if captions.isEmpty {
                    VStack(spacing: 9) {
                        Image(systemName: "captions.bubble").font(.system(size: 29, weight: .light))
                        Text(emptyHint)
                    }
                    .foregroundStyle(.secondary)
                } else {
                    ScrollViewReader { scroller in
                        ScrollView {
                            VStack(alignment: .leading, spacing: 14) {
                                ForEach(captions) { caption in
                                    HStack(alignment: .firstTextBaseline, spacing: 14) {
                                        Text(timestamp(caption.startMS))
                                            .font(.system(.caption, design: .monospaced)).foregroundStyle(.secondary)
                                        VStack(alignment: .leading, spacing: 4) {
                                            if !caption.source.isEmpty {
                                                Text(caption.source).foregroundStyle(.secondary)
                                            }
                                            Text(caption.target).font(.system(size: 16, weight: .medium))
                                        }.frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled)
                                    }.padding(.bottom, caption.id == captions.last?.id ? 14 : 0)
                                    .id(caption.id)
                                }
                            }.padding([.horizontal, .top], 16)
                        }
                        .onChange(of: captions.last?.id) { id in
                            if let id { scroller.scrollTo(id, anchor: .bottom) }
                        }
                    }
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(Color(nsColor: .textBackgroundColor), in: RoundedRectangle(cornerRadius: 12))
            .clipShape(RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(.quaternary))
        }
    }

    private var fileStatus: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let job = session.fileJob {
                HStack {
                    if session.phase == .stopping {
                        Text("正在取消…")
                    } else if job.processedMS == 0 && job.count == 0 {
                        Text("正在加载模型并分析音频…")
                    } else {
                        Text("正在生成字幕")
                    }
                    Spacer()
                    if let duration = job.durationMS {
                        Text("\(timestamp(job.processedMS)) / \(timestamp(duration))")
                    } else {
                        Text("已处理 \(timestamp(job.processedMS))")
                    }
                }.monospacedDigit()
                if let duration = job.durationMS {
                    ProgressView(value: Double(min(duration, job.processedMS)), total: Double(duration))
                } else {
                    ProgressView().progressViewStyle(.linear)
                }
            } else if let notice = session.fileNotice {
                Text(notice.text).lineLimit(2).help(notice.text).textSelection(.enabled)
                    .foregroundStyle(notice.error ? Color.red : Color.secondary)
            } else if models.busy || !installed {
                Text(models.busy ? models.message : "请打开「模型设置」选择并下载模型")
            } else if let result = session.fileResult, result.input == options.input {
                Label(result.exported ? "已导出，可再次另存" : "生成完成，请在退出前导出字幕",
                      systemImage: "checkmark.circle.fill").foregroundStyle(.green)
            } else {
                Text(missingSource ? "请选择本地音视频文件" : "就绪，点击生成字幕")
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .font(.callout).foregroundStyle(.secondary)
    }

    private var status: some View {
        HStack(spacing: 8) {
            if session.phase == .starting || session.phase == .stopping {
                ProgressView().controlSize(.small)
            } else {
                Circle().fill(session.phase == .failed ? Color.red : (active ? .green : .secondary))
                    .frame(width: 8, height: 8)
            }
            let prompt = options.selection.isEmpty ? "请选择音频来源" : "就绪，点击开始\(action)"
            let ready = models.busy ? models.message :
                (installed ? prompt : "请打开「模型设置」选择并下载模型")
            let text = session.phase == .idle ? ready : session.message
            Text(text).lineLimit(2).help(text).textSelection(.enabled)
            Spacer()
            if session.phase != .failed {
                Text(active ? "仅采集所选应用" : "未采集音频").fixedSize()
            }
        }.font(.callout).foregroundStyle(.secondary)
    }
}
