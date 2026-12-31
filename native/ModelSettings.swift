import SwiftUI

extension ModelStore.Catalog {
    var current: ModelStore.Profile? { profiles.first { $0.id == selected && $0.installed } }
}

struct ModelSettings: View {
    @ObservedObject var store: ModelStore
    @ObservedObject var options: LiveOptions
    @Environment(\.dismiss) private var dismiss
    @State private var choice = ""
    @State private var host = "huggingface"

    private func size(_ bytes: Int) -> String {
        ByteCountFormatter.string(fromByteCount: Int64(bytes), countStyle: .decimal)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Label("本地模型", systemImage: "externaldrive").font(.title2.bold())
                Spacer()
                Button { store.refresh() } label: { Image(systemName: "arrow.clockwise") }
                    .help("重新检查本地文件").disabled(store.busy)
            }
            if let catalog = store.catalog {
                let selected = choice.isEmpty ? catalog.selected : choice
                Text("语音识别  ·  Whisper").font(.headline)
                VStack(spacing: 8) {
                    ForEach(catalog.profiles) { item in
                        let picked = selected == item.id
                        Button { choice = item.id } label: {
                            HStack(spacing: 12) {
                                Image(systemName: picked ? "checkmark.circle.fill" : "circle")
                                    .font(.title2).foregroundStyle(picked ? Color.indigo : .secondary)
                                VStack(alignment: .leading, spacing: 4) {
                                    Text(item.name).font(.headline)
                                    Text(item.summary).foregroundStyle(.secondary)
                                }
                                Spacer()
                                VStack(alignment: .trailing, spacing: 4) {
                                    Text(item.id == catalog.current?.id ? (options.usingQwen ? "标准模式" : "正在使用") :
                                         (item.installed ? "已安装" : "需下载 " + size(item.missing_bytes)))
                                    Text("合计 " + size(item.bytes)).foregroundStyle(.secondary)
                                }.font(.callout)
                            }
                            .padding(.horizontal, 14).padding(.vertical, 10)
                            .background(picked ? Color.indigo.opacity(0.08) :
                                Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 10))
                            .overlay(RoundedRectangle(cornerRadius: 10)
                                .strokeBorder(picked ? Color.indigo : Color.secondary.opacity(0.2)))
                            .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                        .accessibilityAddTraits(picked ? .isSelected : [])
                    }
                }.disabled(store.busy)
                if options.qwenAvailable {
                    VStack(alignment: .leading, spacing: 4) {
                        Toggle("低延迟优先使用 Qwen3-ASR（本地试用）", isOn: $options.preferQwen)
                            .disabled(store.busy)
                        Text(options.usingQwen ? "本次实时识别将使用 Qwen3-ASR。" :
                                "仅在实时、低延迟且指定原声语言时可用，其他情况使用上方的 Whisper。")
                            .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    }.frame(maxWidth: .infinity, alignment: .leading)
                }
                VStack(spacing: 8) {
                    detail("音频输入", options.fileMode ? "本地媒体文件" : "ScreenCaptureKit · 仅采集所选应用")
                    if !options.fileMode {
                        detail("人声检测", "Silero VAD · 自动断句")
                    }
                    detail("翻译模型", options.source == options.target ? "同语种，仅转写" : catalog.translation)
                }.padding(12).background(.quaternary.opacity(0.55), in: RoundedRectangle(cornerRadius: 10))
                Text("各档容量均含同一个本地翻译模型。Live 和 Pot 共用文件，各自保存选择。")
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    .help(catalog.directory)
                if let profile = catalog.profiles.first(where: { $0.id == selected }) {
                    if !profile.installed {
                        Picker("下载来源", selection: $host) {
                            Text("Hugging Face").tag("huggingface")
                            Text("ModelScope").tag("modelscope")
                        }
                        .pickerStyle(.segmented).disabled(store.busy)
                    }
                    feedback
                    HStack {
                        if store.busy {
                            Button("取消操作") { store.cancel() }
                        } else {
                            Button("关闭") { dismiss() }.keyboardShortcut(.cancelAction)
                        }
                        Spacer()
                        Button(profile.installed ? "校验并启用" : "下载并启用") {
                            store.activate(profile, host: host)
                        }
                        .buttonStyle(.borderedProminent).disabled(store.busy)
                    }
                }
            } else {
                feedback
                Button("关闭") { dismiss() }.keyboardShortcut(.cancelAction)
            }
        }
        .padding(24).frame(width: 480).tint(.indigo)
        .interactiveDismissDisabled(store.busy)
    }

    private func detail(_ title: String, _ value: String) -> some View {
        HStack(alignment: .firstTextBaseline) {
            Text(title).foregroundStyle(.secondary)
            Spacer(minLength: 12)
            Text(value).fontWeight(.medium).multilineTextAlignment(.trailing)
        }
        .accessibilityElement(children: .combine)
    }

    private var feedback: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let progress = store.progress {
                ProgressView(value: progress)
            }
            HStack {
                if store.busy && store.progress == nil { ProgressView().controlSize(.small) }
                Text(store.message.isEmpty ? "仅在确认下载时联网，校验通过后才会切换。" : store.message)
                    .lineLimit(3).help(store.message).textSelection(.enabled)
                if let progress = store.progress {
                    Spacer()
                    Text(progress.formatted(.percent)).monospacedDigit()
                }
            }.font(.callout).foregroundStyle(store.failed ? Color.red : .secondary)
        }
    }
}
