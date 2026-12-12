import AppKit
import SwiftUI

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

    func refresh(_ session: LiveSession) {
        var ids = Set<String>()
        applications = NSWorkspace.shared.runningApplications.compactMap { app -> SourceApp? in
            guard app.activationPolicy == .regular, !app.isTerminated,
                  let id = app.bundleIdentifier, id != Bundle.main.bundleIdentifier,
                  let name = app.localizedName, ids.insert(id).inserted else { return nil }
            return SourceApp(id: id, name: name)
        }.sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
        if !selection.isEmpty && !ids.contains(selection) {
            session.stop()
            selection = ""
        }
    }

    func start(_ session: LiveSession) {
        guard applications.contains(where: { $0.id == selection }) else { return }
        session.start(bundleID: selection, source: source, target: target,
                      bilingual: bilingual, overlay: overlay, threshold: quiet ? 45 : 180,
                      context: context)
    }
}

struct LiveControl: View {
    @ObservedObject var options: LiveOptions
    @ObservedObject var session: LiveSession
    @ObservedObject var models: ModelStore
    let languages: CaptionLanguages
    @State private var showModels = false
    private var installed: Bool { models.catalog?.current != nil }
    private var action: String { options.source == options.target ? "转写" : "翻译" }
    private let workspace = NSWorkspace.shared.notificationCenter
    private var active: Bool {
        session.phase == .starting || session.phase == .running || session.phase == .stopping
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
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
                    if active { session.stop() } else { options.start(session) }
                } label: {
                    Label(active ? "停止\(action)" : "开始\(action)", systemImage: active ? "stop.fill" : "play.fill")
                        .frame(minWidth: 98, minHeight: 22)
                }
                .buttonStyle(.borderedProminent)
                .tint(active ? .red : .indigo)
                .controlSize(.large)
                .keyboardShortcut(.return, modifiers: .command)
                .disabled(session.phase == .stopping || (!active && (options.selection.isEmpty || !installed || models.busy)))
            }

            settings.disabled(active)
            preview
            status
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
        .onReceive(workspace.publisher(for: NSWorkspace.didLaunchApplicationNotification)) { _ in
            options.refresh(session)
        }
        .onReceive(workspace.publisher(for: NSWorkspace.didTerminateApplicationNotification)) { _ in
            options.refresh(session)
        }
    }

    private var settings: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(spacing: 12) {
                Text("音频来源").fontWeight(.medium)
                let apps = options.applications.map { ($0.id, $0.name) }
                choices("音频来源", $options.selection, [("", "选择正在播放声音的应用")] + apps)
                Button { options.refresh(session) } label: {
                    Image(systemName: "arrow.clockwise")
                }.help("刷新应用列表").accessibilityLabel("刷新应用列表")
            }
            HStack(spacing: 12) {
                Text("字幕语言").fontWeight(.medium)
                choices("原声语言", $options.source, languages.sources)
                Image(systemName: "arrow.right").foregroundStyle(.secondary)
                choices("目标语言", $options.target, languages.targets)
            }
            Divider()
            HStack(spacing: 0) {
                if options.source == options.target {
                    Text("同语种，仅转写").foregroundStyle(.secondary)
                } else {
                    Toggle("双语字幕", isOn: $options.bilingual)
                    Spacer(minLength: 6)
                    Toggle("参考前文", isOn: $options.context)
                        .help("翻译时参考上一句原文。遇到译文重复上一句时，可停止翻译后关闭。")
                }
                Spacer(minLength: 6)
                Toggle("悬浮字幕", isOn: $options.overlay)
                Spacer(minLength: 6)
                Toggle("低音量模式", isOn: $options.quiet)
                    .help("提高对轻声的敏感度。背景音乐频繁触发识别时可以关闭。")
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

    private var preview: some View {
        VStack(spacing: 10) {
            HStack {
                Text("字幕预览").font(.headline)
                Spacer()
                Button { session.clear() } label: {
                    Label("清空", systemImage: "trash")
                }.buttonStyle(.borderless).disabled(session.captions.isEmpty)
            }
            Group {
                if session.captions.isEmpty {
                    VStack(spacing: 9) {
                        Image(systemName: "captions.bubble").font(.system(size: 29, weight: .light))
                        Text(active ? "识别到语音后，字幕会显示在这里" : "开始\(action)后，在这里查看字幕")
                    }
                    .foregroundStyle(.secondary)
                } else {
                    ScrollViewReader { scroller in
                        ScrollView {
                            VStack(alignment: .leading, spacing: 14) {
                                ForEach(session.captions) { caption in
                                    HStack(alignment: .firstTextBaseline, spacing: 14) {
                                        let seconds = caption.startMS / 1000
                                        Text(String(format: "%02d:%02d", seconds / 60, seconds % 60))
                                            .font(.system(.caption, design: .monospaced)).foregroundStyle(.secondary)
                                        VStack(alignment: .leading, spacing: 4) {
                                            if !caption.source.isEmpty {
                                                Text(caption.source).foregroundStyle(.secondary)
                                            }
                                            Text(caption.target).font(.system(size: 16, weight: .medium))
                                        }.frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled)
                                    }.padding(.bottom, caption.id == session.captions.last?.id ? 14 : 0)
                                    .id(caption.id)
                                }
                            }.padding([.horizontal, .top], 16)
                        }
                        .onChange(of: session.captions.last?.id) { id in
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
