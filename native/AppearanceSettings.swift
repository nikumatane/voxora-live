import AppKit
import SwiftUI

private let violet = Color(red: 0.49, green: 0.30, blue: 0.89)

private extension CaptionAppearance.Layout {
    var title: String {
        switch self {
        case .floating: return "悬浮"
        case .classic: return "经典底栏"
        case .bubbles: return "逐句气泡"
        case .reading: return "阅读栏"
        }
    }
}

struct AppearanceSettings: View {
    @Environment(\.dismiss) private var dismiss
    @Environment(\.colorScheme) private var scheme
    @Binding private var appearance: CaptionAppearance
    @State private var draft: CaptionAppearance
    @State private var saveFailed = false
    @State private var screens = NSScreen.screens
    private let transcribing: Bool

    init(appearance: Binding<CaptionAppearance>, transcribing: Bool) {
        _appearance = appearance
        _draft = State(initialValue: appearance.wrappedValue)
        self.transcribing = transcribing
    }

    // A same-language session hides the original without changing the user's translation preset.
    private var sample: CaptionAppearance {
        var value = draft
        if transcribing { value.bilingual = false }
        return value
    }

    var body: some View {
        VStack(spacing: 12) {
            HStack(spacing: 9) {
                Image(nsImage: NSApp.applicationIconImage).resizable().frame(width: 36, height: 36)
                Text("字幕外观").font(.system(size: 19, weight: .semibold))
                Spacer()
                Button { draft = CaptionAppearance() } label: {
                    Label("恢复默认", systemImage: "arrow.counterclockwise")
                }
                .buttonStyle(.borderless)
            }
            layouts
            CaptionSample(settings: sample)
                .frame(height: 166)
                .background { Landscape() }
                .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(.black.opacity(0.1)))
                .accessibilityLabel("字幕样式预览")
            HStack(spacing: 12) {
                label("位置")
                AnchorGrid(selection: $draft.anchor)
                VStack(spacing: 9) {
                    displays
                    if transcribing {
                        Text("同语种，仅转写").foregroundStyle(.secondary)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    } else {
                        languages
                    }
                }
                .padding(.leading, 10)
            }
            VStack(spacing: 10) {
                slider("垂直微调", $draft.verticalOffset, CaptionAppearance.verticalOffsetRange, "%")
                    .help("按屏幕可用高度调整。正值上移，负值下移，0 回到所选位置。")
                slider("字号", $draft.fontSize, 16...40, " pt")
                slider("最大宽度", $draft.widthPercent, 20...95, "%")
                slider("不透明度", Binding(get: { draft.opacity * 100 },
                                        set: { draft.opacity = $0 / 100 }), 0...100, "%")
                    .help("调整字幕背景的不透明度")
                palette
                HStack(spacing: 12) {
                    label("定稿停留")
                    Picker("定稿停留", selection: $draft.holdSeconds) {
                        ForEach([3.0, 5, 8, 12, 20, 30], id: \.self) { Text("\(Int($0)) 秒").tag($0) }
                        Text("保持显示").tag(0.0)
                    }
                    .labelsHidden().frame(width: 105)
                    Spacer()
                    if draft.isList {
                        Stepper("保留 \(draft.history) 条", value: $draft.history, in: 2...6)
                            .monospacedDigit().fixedSize()
                    }
                }
            }
            Divider()
            actions
        }
        .padding(20)
        .frame(width: 460)
        .tint(scheme == .dark ? Color(red: 0.72, green: 0.62, blue: 1) : violet)
        .background(.ultraThinMaterial)
        .alert("未能保存外观预设", isPresented: $saveFailed) { Button("好", role: .cancel) {} }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didChangeScreenParametersNotification)) {
            _ in screens = NSScreen.screens
        }
    }

    private var layouts: some View {
        HStack(spacing: 2) {
            ForEach(CaptionAppearance.Layout.allCases, id: \.self) { layout in
                let selected = draft.layout == layout
                Button { draft.select(layout) } label: {
                    Text(layout.title)
                        .fontWeight(selected ? .semibold : .medium)
                        .foregroundStyle(selected ? .white : Color.primary)
                        .frame(maxWidth: .infinity, minHeight: 29)
                        .background(selected ? violet : .clear, in: Capsule())
                        .contentShape(Capsule())
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(selected ? .isSelected : [])
            }
        }
        .padding(3)
        .background(.quaternary, in: Capsule())
    }

    private var displays: some View {
        let choices = screens.compactMap { screen -> (UInt32, String)? in
            let number = screen.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber
            return number.map { ($0.uint32Value, screen.localizedName) }
        }
        return Picker("显示器", selection: $draft.displayID) {
            Text("自动").tag(UInt32(0))
            ForEach(choices, id: \.0) { item in Text(item.1).tag(item.0) }
            if draft.displayID != 0 && !choices.contains(where: { $0.0 == draft.displayID }) {
                Text("已断开，自动选择").tag(draft.displayID)
            }
        }
    }

    private var languages: some View {
        Picker("字幕", selection: Binding(
            get: { draft.bilingual ? (draft.sourceFirst ? 2 : 1) : 0 },
            set: { draft.bilingual = $0 != 0; draft.sourceFirst = $0 == 2 }
        )) {
            Text("仅译文").tag(0)
            Text("译文在上").tag(1)
            Text("原文在上").tag(2)
        }
        .labelsHidden().pickerStyle(.segmented).tint(violet)
    }

    private func label(_ title: String) -> some View {
        Text(title).fontWeight(.medium).frame(width: 64, alignment: .leading)
    }

    private func slider(_ title: String, _ value: Binding<Double>,
                        _ range: ClosedRange<Double>, _ unit: String) -> some View {
        HStack(spacing: 12) {
            label(title)
            Slider(value: Binding(get: { value.wrappedValue }, set: { value.wrappedValue = $0.rounded() }),
                   in: range) { Text(title) }.labelsHidden()
            let sign = range.lowerBound < 0 && value.wrappedValue > 0 ? "+" : ""
            Text("\(sign)\(Int(value.wrappedValue.rounded()))\(unit)")
                .monospacedDigit().foregroundStyle(.secondary)
                .frame(width: 45, alignment: .trailing)
        }
    }

    private var palette: some View {
        let colors = [(0xffffff, "白色"), (0x202124, "墨黑"), (0xdaf7fa, "冰蓝"),
                      (0xffefd9, "米白"), (0xffdf75, "暖黄"), (0xdac3ff, "淡紫")]
        return HStack(spacing: 12) {
            label("文字颜色")
            ForEach(colors, id: \.0) { rgb, name in
                let selected = draft.textRGB == rgb
                let color = Color(red: Double(rgb >> 16) / 255, green: Double(rgb >> 8 & 255) / 255,
                                  blue: Double(rgb & 255) / 255)
                Button { draft.textRGB = rgb } label: {
                    Circle().fill(color)
                        .overlay(Circle().strokeBorder(.primary.opacity(0.15)))
                        .padding(4)
                        .overlay(Circle().strokeBorder(selected ? violet : .clear, lineWidth: 2))
                        .frame(width: 29, height: 29)
                }
                .buttonStyle(.plain)
                .frame(maxWidth: .infinity)
                .accessibilityLabel(name)
                .accessibilityAddTraits(selected ? .isSelected : [])
                .help(name)
            }
        }
    }

    private var actions: some View {
        HStack(spacing: 12) {
            Button("取消") { dismiss() }.keyboardShortcut(.cancelAction)
            Spacer()
            Button("应用") { apply() }
                .help("保留到退出 Voxora Live")
            Button {
                do {
                    try draft.save()
                    apply()
                } catch {
                    saveFailed = true
                }
            } label: {
                Text("保存为预设").frame(minWidth: 128, minHeight: 23)
            }
            .buttonStyle(.borderedProminent).tint(violet)
            .keyboardShortcut(.defaultAction)
            .help("立即应用并设为下次启动时的外观")
        }
        .controlSize(.large)
    }

    private func apply() {
        appearance = draft
        dismiss()
    }
}

private struct AnchorGrid: View {
    @Binding var selection: Int
    private let names = ["左上", "上方居中", "右上", "左侧", "正中", "右侧", "左下", "下方居中", "右下"]

    var body: some View {
        Grid(horizontalSpacing: 0, verticalSpacing: 0) {
            ForEach(0..<3) { row in
                GridRow {
                    ForEach(0..<3) { column in
                        let anchor = row * 3 + column
                        let selected = selection == anchor
                        Button { selection = anchor } label: {
                            Circle().fill(selected ? violet : Color.secondary.opacity(0.4))
                                .frame(width: 9, height: 9)
                                .frame(width: 23, height: 19)
                                .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                        .help(names[anchor])
                        .accessibilityLabel(names[anchor])
                        .accessibilityAddTraits(selected ? .isSelected : [])
                    }
                }
            }
        }
        .padding(4)
        .background(.quaternary, in: RoundedRectangle(cornerRadius: 10))
    }
}

private struct CaptionSample: NSViewRepresentable {
    let settings: CaptionAppearance

    func makeNSView(context: Context) -> SubtitlePreview { SubtitlePreview(frame: .zero) }

    func updateNSView(_ nsView: SubtitlePreview, context: Context) {
        nsView.appearanceSettings = settings
    }
}

// An offline backdrop with both bright and dark areas, independent of the user's video.
private struct Landscape: View {
    var body: some View {
        Canvas { context, size in
            let w = size.width, h = size.height
            context.fill(Path(CGRect(origin: .zero, size: size)), with: .linearGradient(
                Gradient(colors: [Color(red: 0.42, green: 0.56, blue: 0.78),
                                  Color(red: 0.98, green: 0.78, blue: 0.65),
                                  Color(red: 0.58, green: 0.47, blue: 0.70)]),
                startPoint: .zero, endPoint: CGPoint(x: w * 0.18, y: h)))
            context.fill(Path(ellipseIn: CGRect(x: w * 0.21, y: h * 0.27, width: 27, height: 27)),
                         with: .color(.white.opacity(0.84)))
            let ridges: [[CGFloat]] = [
                [0.46, 0.38, 0.51, 0.57, 0.43, 0.50, 0.37, 0.45, 0.36],
                [0.48, 0.58, 0.56, 0.68, 0.64, 0.52, 0.56, 0.45, 0.51],
                [0.64, 0.60, 0.70, 0.78, 0.67, 0.66, 0.53, 0.65, 0.56],
                [0.76, 0.72, 0.76, 0.89, 0.82, 0.76, 0.70, 0.68, 0.58]
            ]
            for heights in ridges {
                var path = Path()
                path.move(to: CGPoint(x: 0, y: h))
                for (x, height) in heights.enumerated() {
                    path.addLine(to: CGPoint(x: w * CGFloat(x) / CGFloat(heights.count - 1), y: h * height))
                }
                path.addLine(to: CGPoint(x: w, y: h))
                context.fill(path, with: .color(Color(red: 0.05, green: 0.13, blue: 0.26).opacity(0.42)))
            }
        }
    }
}
