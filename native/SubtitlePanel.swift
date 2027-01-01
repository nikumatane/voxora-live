// Shared drawing for the click-through overlay and the settings preview.
// Layout uses a top-left origin. Only NSPanel placement needs screen coordinates.
import AppKit

struct SubtitleLine: Decodable, Equatable {
    enum Phase: String, Decodable { case draft, final, cancel }
    let id: Int
    let phase: Phase
    let target: String
    let source: String

    static func parse(_ line: String, structured: Bool, index: Int) -> Self? {
        if structured { return try? JSONDecoder().decode(Self.self, from: Data(line.utf8)) }
        return Self(id: index, phase: .final, target: line, source: "")
    }
}

// Keep the last confirmed text beneath a provisional continuation so that
// cancelling the draft also works for a single-line layout.
struct SubtitleHistory {
    private var confirmed: [SubtitleLine] = []
    private var draft: SubtitleLine?
    let limit: Int

    init(limit: Int) { self.limit = limit }

    var visible: [SubtitleLine] {
        guard let draft else { return confirmed }
        var lines = confirmed
        if lines.last?.id == draft.id { lines.removeLast() }
        lines.append(draft)
        return Array(lines.suffix(limit))
    }

    mutating func apply(_ line: SubtitleLine) -> Bool {
        switch line.phase {
        case .cancel:
            guard draft?.id == line.id else { return false }
            draft = nil
        case .draft:
            guard line.id >= (draft?.id ?? confirmed.last?.id ?? line.id) else { return false }
            draft = line
        case .final:
            if let index = confirmed.firstIndex(where: { $0.id == line.id }) {
                confirmed[index] = line
            } else {
                guard line.id > (confirmed.last?.id ?? Int.min) else { return false }
                confirmed.append(line)
                if confirmed.count > limit { confirmed.removeFirst() }
            }
            if let draft, draft.id <= line.id { self.draft = nil }
        }
        return true
    }

    mutating func clear() {
        draft = nil
        confirmed.removeAll()
    }
}

private extension NSColor {
    convenience init(rgb: Int, alpha: CGFloat = 1) {
        self.init(srgbRed: CGFloat(rgb >> 16 & 255) / 255, green: CGFloat(rgb >> 8 & 255) / 255,
                  blue: CGFloat(rgb & 255) / 255, alpha: alpha)
    }
}

@MainActor
struct SubtitleLayout {
    private static let options: NSString.DrawingOptions = [.usesLineFragmentOrigin, .usesFontLeading]

    private struct Row {
        let text: NSAttributedString
        let draft: Bool
        let inset: CGFloat
        var frame: NSRect
    }

    private let settings: CaptionAppearance
    private let rows: [Row]
    let frame: NSRect

    init(lines: [SubtitleLine], settings s: CaptionAppearance, screen: NSSize,
         maxHeightFraction: CGFloat = 0.45) {
        settings = s
        let isRail = s.layout == .reading
        let isClassic = s.layout == .classic
        let gap: CGFloat = isRail ? 6 : 8
        let edge: CGFloat = min(32, screen.width * 0.035)
        let safeWidth = floor(screen.width - 2 * edge)
        let width = min(safeWidth, screen.width * s.widthPercent / 100,
                        isClassic ? 980 : CGFloat.infinity).rounded(.down)
        let railPadding: CGFloat = isRail ? 10 : 0
        let heightLimit = screen.height * maxHeightFraction
        var height = railPadding * 2
        var result: [Row] = []
        for (age, line) in lines.reversed().prefix(s.isList ? s.history : 1).enumerated() {
            let draft = line.phase == .draft
            let inset: CGFloat = s.layout == .floating ? 30 : (s.layout == .bubbles && draft ? 18 : 0)
            let padding: CGFloat = isRail ? 16 : 24
            var widthLimit = width
            var fontSize = s.fontSize
            var text: NSAttributedString
            var size: NSSize
            repeat {
                let available = max(1, widthLimit - 40 - inset)
                text = Self.styled(line, age: age, settings: s, fontSize: fontSize)
                size = text.boundingRect(with: NSSize(width: available, height: .greatestFiniteMagnitude),
                                         options: Self.options).size
                if age > 0 || height + ceil(size.height) + padding <= heightLimit { break }
                if fontSize > 14 {
                    fontSize = max(14, fontSize - 2)
                } else if widthLimit < safeWidth {
                    // Rescue a long bilingual continuation at the minimum readable size.
                    // Only the newest caption can exceed the user's preferred width.
                    widthLimit = min(safeWidth, widthLimit + max(40, ceil(widthLimit / 4)))
                } else { break }
            } while true
            let rowHeight = min(ceil(size.height) + padding, floor(screen.height - 2 * edge - 2 * railPadding))
            let rowWidth = isRail || isClassic ? widthLimit : min(widthLimit, ceil(size.width) + 42 + inset)
            if age > 0 {
                if height + gap + rowHeight > heightLimit { break }
                height += gap
            }
            height += rowHeight
            result.append(Row(text: text, draft: draft, inset: inset,
                              frame: NSRect(x: 0, y: height - railPadding, width: rowWidth, height: rowHeight)))
        }

        // Keep the transparent window at the configured width. Only the
        // capsules grow or shrink, except for the long-caption rescue above.
        let panelWidth = result.reduce(width) { max($0, $1.frame.width) }
        let alignment = CGFloat(s.anchor % 3) / 2
        func alignedX(_ width: CGFloat) -> CGFloat {
            (edge + alignment * (screen.width - 2 * edge - width)).rounded()
        }
        let x = alignedX(panelWidth)
        for index in result.indices {
            result[index].frame.origin.x = alignedX(result[index].frame.width) - x
            result[index].frame.origin.y = height - result[index].frame.minY
        }
        rows = result
        let bottom = s.isList ? edge : 70
        let anchorY = [edge, (screen.height - height) / 2, screen.height - height - bottom][s.anchor / 3]
        let offset = (screen.height * s.verticalOffset / 100).rounded()
        let y = max(0, min(screen.height - height, max(edge, anchorY.rounded()) - offset))
        frame = NSRect(x: x, y: y, width: panelWidth, height: height)
    }

    private static func styled(_ line: SubtitleLine, age: Int, settings s: CaptionAppearance,
                               fontSize: CGFloat) -> NSAttributedString {
        let style = NSMutableParagraphStyle()
        style.alignment = s.isList ? .natural : .center
        style.lineSpacing = 2
        style.paragraphSpacing = 3
        func attributed(_ text: String, source: Bool) -> NSAttributedString {
            let color = NSColor(rgb: s.textRGB, alpha: max(0.70, 1 - CGFloat(age) * 0.10) * (source ? 0.82 : 1))
            let font = NSFont.systemFont(ofSize: source ? max(12, fontSize * 0.70) : fontSize,
                                         weight: source || age > 0 ? .regular : .medium)
            var attributes: [NSAttributedString.Key: Any] = [
                .font: font, .foregroundColor: color, .paragraphStyle: style,
            ]
            if s.opacity < 0.45 {
                attributes[.strokeColor] = s.lightBackground ? NSColor.white : NSColor.black
                attributes[.strokeWidth] = -2.5
            }
            return NSAttributedString(string: text, attributes: attributes)
        }
        let target = attributed(line.target, source: false)
        if !s.bilingual || line.source.isEmpty || line.source == line.target { return target }
        let source = attributed(line.source, source: true)
        let result = NSMutableAttributedString(attributedString: s.sourceFirst ? source : target)
        result.append(attributed("\n", source: s.sourceFirst))
        result.append(s.sourceFirst ? target : source)
        return result
    }

    private var accent: NSColor { NSColor(rgb: settings.lightBackground ? 0x6943dc : 0xc4acff) }

    private func backdrop(_ rect: NSRect, age: Int, draft: Bool) {
        let s = settings
        if s.layout == .classic {
            (s.lightBackground ? NSColor.white : .black).withAlphaComponent(s.opacity).setFill()
            rect.fill()
            return
        }
        let floating = s.layout == .floating
        let radius = floating ? min(rect.height / 2, 30) : (s.layout == .reading ? 22 : 17)
        let path = NSBezierPath(roundedRect: rect.insetBy(dx: 0.5, dy: 0.5), xRadius: radius, yRadius: radius)
        guard s.opacity > 0 else { return }
        let opacity = s.opacity * max(0.86, 1 - CGFloat(age) * 0.05)
        let top = NSColor(rgb: s.lightBackground ? 0xffffff : (draft ? 0x302b48 : 0x26262f), alpha: opacity)
        let bottom = NSColor(rgb: s.lightBackground ? 0xeceaf6 : 0x12121a, alpha: opacity)
        NSGradient(starting: top, ending: bottom)?.draw(in: path, angle: 90)
        (draft ? accent : (s.lightBackground ? NSColor.black : .white))
            .withAlphaComponent(draft ? 0.5 : 0.23).setStroke()
        path.stroke()
    }

    func draw() {
        let s = settings
        if s.layout == .reading { backdrop(NSRect(origin: .zero, size: frame.size), age: 0, draft: false) }
        for (age, row) in rows.enumerated() {
            let r = row.frame
            if s.layout != .reading { backdrop(r, age: age, draft: row.draft) }
            accent.setFill()
            if s.layout == .floating {
                // A quiet waveform keeps the text in the same place when a draft settles.
                let bars: [CGFloat] = row.draft ? [9, 19, 14, 7] : [6, 12, 16, 8]
                for (index, h) in bars.enumerated() {
                    let bar = NSRect(x: r.minX + 20 + CGFloat(index) * 4.5, y: r.midY - h/2, width: 3, height: h)
                    NSBezierPath(roundedRect: bar, xRadius: 1.5, yRadius: 1.5).fill()
                }
            } else if s.layout == .reading && age == 0 {
                let bar = NSRect(x: 10, y: r.minY + 9, width: 3, height: r.height - 18)
                NSBezierPath(roundedRect: bar, xRadius: 1.5, yRadius: 1.5).fill()
            } else if row.draft && s.layout == .bubbles {
                NSBezierPath(ovalIn: NSRect(x: r.minX + 18, y: r.midY - 4, width: 8, height: 8)).fill()
            }
            var rect = r.insetBy(dx: 20, dy: s.layout == .reading ? 8 : 12)
            rect.origin.x += row.inset
            rect.size.width -= row.inset
            row.text.draw(with: rect, options: Self.options)
        }
    }
}

@MainActor
final class SubtitlePreview: NSView {
    var appearanceSettings = CaptionAppearance() { didSet { needsDisplay = true } }
    override var isFlipped: Bool { true }

    override func draw(_ dirtyRect: NSRect) {
        guard !bounds.isEmpty else { return }
        let sample = [
            SubtitleLine(id: 1, phase: .final, target: "先定一个小目标。", source: "Start with a small goal."),
            SubtitleLine(id: 2, phase: .final, target: "选个喜欢的话题。", source: "Pick a topic you enjoy."),
            SubtitleLine(id: 3, phase: .draft, target: "每天练习十分钟。", source: "Ten minutes a day."),
        ]
        let scale: CGFloat = appearanceSettings.isList ? 0.47 : 0.54
        let screen = NSSize(width: bounds.width / scale, height: bounds.height / scale)
        // The short preview is a crop. Make room for several rows in list mode.
        let layout = SubtitleLayout(lines: sample, settings: appearanceSettings, screen: screen,
                                    maxHeightFraction: 0.8)
        NSGraphicsContext.saveGraphicsState()
        let context = NSGraphicsContext.current?.cgContext
        context?.scaleBy(x: scale, y: scale)
        context?.translateBy(x: layout.frame.minX, y: layout.frame.minY)
        layout.draw()
        NSGraphicsContext.restoreGraphicsState()
    }
}

@MainActor
final class SubtitleCanvas: NSView {
    var content: SubtitleLayout? { didSet { needsDisplay = true } }
    override var isFlipped: Bool { true }
    override func draw(_ dirtyRect: NSRect) {
        // A shorter caption can leave old pixels outside its rounded corners.
        NSGraphicsContext.current?.cgContext.clear(dirtyRect)
        content?.draw()
    }
}

@MainActor
final class SubtitlePanel {
    private let panel = NSPanel(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel],
                                backing: .buffered, defer: false)
    private let canvas = SubtitleCanvas()
    private let settings = CaptionAppearance.fromEnvironment()
    private let structured = ProcessInfo.processInfo.environment["VOXORA_OVERLAY_V2"] == "1"
    private var history: SubtitleHistory
    private var expiry: Timer?

    init() {
        history = SubtitleHistory(limit: settings.isList ? settings.history : 1)
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.level = .floating
        panel.ignoresMouseEvents = true
        panel.hidesOnDeactivate = false
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        panel.contentView = canvas
    }

    private func clear() {
        expiry?.invalidate()
        history.clear()
        panel.orderOut(nil)
    }

    func show(_ text: String, index: Int) -> Bool {
        if text.isEmpty {
            clear()
            return false
        }
        guard let line = SubtitleLine.parse(text, structured: structured, index: index),
              history.apply(line) else { return panel.isVisible }
        let lines = history.visible
        guard !lines.isEmpty else {
            clear()
            return false
        }
        let screen = NSScreen.screens.first {
            ($0.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber)?.uint32Value == settings.displayID
        } ?? NSScreen.main
        guard let bounds = screen?.visibleFrame else { return false }
        let layout = SubtitleLayout(lines: lines, settings: settings, screen: bounds.size)
        let frame = NSRect(x: bounds.minX + layout.frame.minX, y: bounds.maxY - layout.frame.maxY,
                           width: layout.frame.width, height: layout.frame.height)
        if panel.frame != frame { panel.setFrame(frame, display: false) }
        canvas.content = layout
        panel.displayIfNeeded()
        panel.orderFrontRegardless()
        expiry?.invalidate()
        if settings.holdSeconds > 0, lines.last?.phase == .final {
            expiry = Timer.scheduledTimer(withTimeInterval: settings.holdSeconds, repeats: false) { [weak self] timer in
                MainActor.assumeIsolated {
                    if self?.expiry === timer { self?.clear() }
                }
            }
        }
        return panel.isVisible
    }
}
