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
    @Published var source = "auto" {
        didSet { if source != oldValue { glossary = nil } }
    }
    @Published var target = CaptionLanguages.defaultTarget {
        didSet { if target != oldValue { glossary = nil } }
    }
    @Published var glossary: URL?
    @Published var appearance = CaptionAppearance.saved()
    @Published var fileBilingual = true
    @Published var context = true
    @Published var overlay = true
    @Published var quiet = true
    @Published var lowLatency = false
    let qwenAvailable = !(liveEnvironment()["VOXORA_TRIAL_QWEN"] ?? "").isEmpty
    @Published var preferQwen = true
    var usingQwen: Bool { qwenAvailable && preferQwen && !fileMode && lowLatency && source != "auto" }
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
            session.startFile(input: input, source: source, target: target, bilingual: fileBilingual,
                              context: fileContext, smart: smart, glossary: glossary)
            return
        }
        guard applications.contains(where: { $0.id == selection }) else { return }
        session.start(bundleID: selection, source: source, target: target,
                      bilingual: appearance.bilingual, overlay: overlay, threshold: quiet ? 45 : 180,
                      context: context, lowLatency: lowLatency, appearance: appearance,
                      useQwen: usingQwen, glossary: glossary)
    }
}

struct LiveControl: View {
    @ObservedObject var options: LiveOptions
    @ObservedObject var session: LiveSession
    @ObservedObject var models: ModelStore
    let languages: CaptionLanguages
    @State private var showModels = false
    @State private var showAppearance = false
    @State private var showMetrics = false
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
                    Label(options.usingQwen && installed ? "Qwen3-ASR · 试用" : models.catalog?.current?.name ?? "模型设置", systemImage: "shippingbox")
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
        .sheet(isPresented: $showModels) {
            ModelSettings(store: models, options: options)
        }
        .sheet(isPresented: $showAppearance) {
            AppearanceSettings(appearance: $options.appearance, transcribing: options.source == options.target)
        }
        .dropDestination(for: URL.self) { urls, _ in
            guard !active, !showModels, !showAppearance else { return false }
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

    private func openGlossary() {
        let panel = NSOpenPanel()
        panel.title = "选择翻译术语表"
        panel.message = #"选择 UTF-8 编码的 JSON 文件，例如 {"token": "词元"}。更换语言或退出后会清除选择。"#
        panel.allowedContentTypes = [.json]
        if panel.runModal() == .OK, let url = panel.url { options.glossary = url }
    }

    private var glossaryMenu: some View {
        Menu {
            if let url = options.glossary {
                Text(url.lastPathComponent)
                Button("更换术语表…", action: openGlossary)
                Button("取消使用") { options.glossary = nil }
            } else {
                Button("选择 JSON 文件…", action: openGlossary)
            }
        } label: {
            Label("术语表", systemImage: options.glossary == nil ? "book.closed" : "checkmark.circle.fill")
        }
        .fixedSize().controlSize(.regular)
        .help(options.glossary?.path ?? "用本地词表提示翻译模型，切换语言时清除选择")
        .accessibilityValue(options.glossary?.lastPathComponent ?? "未使用")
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
                if options.source != options.target { glossaryMenu }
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
                    Toggle("双语字幕", isOn: fileMode ? $options.fileBilingual : $options.appearance.bilingual)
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
                    Button { showAppearance = true } label: {
                        Label("外观", systemImage: "slider.horizontal.3")
                    }
                    .buttonStyle(.borderless).padding(.leading, 6)
                    .help("设置悬浮字幕的样式、位置和停留时间")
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
                    Button { showMetrics = true } label: {
                        let text = session.metrics.last?.total_ms.map { String(format: "%.0f ms", $0) }
                        Label(text ?? "耗时", systemImage: "speedometer").monospacedDigit()
                    }
                    .buttonStyle(.borderless)
                    .help("查看实时字幕的估算延迟和各环节耗时")
                    .popover(isPresented: $showMetrics) { LiveMetricsView(session: session) }
                    Button { session.clear() } label: {
                        Label("清空", systemImage: "trash")
                    }
                    .buttonStyle(.borderless)
                    .disabled(captions.isEmpty && session.metrics.isEmpty &&
                              session.captureMetric == nil && session.overlayMS == nil)
                    .help("清空字幕预览和耗时记录")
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

struct LiveMetricsView: View {
    @ObservedObject var session: LiveSession

    private func timing(_ name: String, _ ms: Double) -> some View {
        HStack {
            Text(name).foregroundStyle(.secondary)
            Spacer()
            Text(String(format: ms > 0 && ms < 1 ? "%.2f ms" : "%.1f ms", ms))
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Label("实时字幕耗时", systemImage: "speedometer").font(.headline)
                Spacer()
                if let batch = session.metrics.last {
                    Text("累计丢段 \(batch.dropped)").foregroundStyle(.secondary)
                }
            }
            if let batch = session.metrics.last {
                if let summary = session.latencySummary {
                    HStack {
                        Text("P50  " + String(format: "%.0f ms", summary.p50))
                        Spacer()
                        Text("P95  " + String(format: "%.0f ms", summary.p95))
                    }.font(.headline).foregroundStyle(.indigo)
                    Text("最近 \(session.metrics.count) 批，其中 \(summary.count) 批可估算延迟")
                        .font(.caption).foregroundStyle(.secondary)
                }
                Divider()
                HStack {
                    Text("最近一批 · \(batch.cues) 条字幕")
                    Spacer()
                    if batch.cues > 1, let first = batch.first_ms {
                        Text(String(format: "首条 %.0f ms", first)).foregroundStyle(.secondary)
                    }
                    if let total = batch.total_ms { Text(String(format: "整批 %.0f ms", total)) }
                }.fontWeight(.semibold)
                VStack(spacing: 3) {
                    if let wait = batch.wait_ms { timing("等待断句", wait) }
                    timing("排队", batch.queue_ms)
                    timing("音频预处理", batch.prep_ms)
                    timing("识别准备", batch.asr_setup_ms)
                    timing("语音解码", batch.asr_decode_ms)
                    timing("翻译", batch.mt_ms)
                    timing("输出", batch.output_ms)
                    if let other = batch.other_ms { timing("其他", other) }
                }
            } else {
                Text("收到实时字幕后显示耗时。仅在本机内存中保留最近 100 批有字幕的记录。")
                    .foregroundStyle(.secondary)
            }
            if session.metrics.last?.vad_ms != nil || session.captureMetric != nil || session.overlayMS != nil {
                Divider()
                Text("单独计时 · 不累加到 P50 / P95").fontWeight(.semibold)
                VStack(spacing: 3) {
                    if let batch = session.metrics.last {
                        if let first = batch.onset_to_first_ms {
                            timing(batch.joined == true ? "续讲到首次更新" : "开口到浮窗首字", first)
                        }
                        if let asr = batch.cumulative_asr_ms { timing("识别合计（含提前识别）", asr) }
                        if let draft = batch.draft_mt_ms { timing("草稿翻译", draft) }
                    }
                    if let capture = session.captureMetric {
                        if let delay = capture.capture_ms, delay >= 0 { timing("采集延迟（近 1 秒均值）", delay) }
                        timing("写入 PCM（近 1 秒均值）", capture.pcm_ms)
                    }
                    if let vad = session.metrics.last?.vad_ms { timing("人声检测（与收音重叠）", vad) }
                    if let overlay = session.overlayMS { timing("最近浮窗接收到 AppKit 提交", overlay) }
                }
            }
            if !session.metrics.isEmpty {
                Text("延迟从最后一帧人声估算至整批字幕发出，未计入屏幕绘制。")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
        .font(.callout).monospacedDigit().padding(16).frame(width: 344)
        .fixedSize(horizontal: false, vertical: true)
    }
}
