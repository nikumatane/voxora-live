// swiftc -parse-as-library CaptionAppearance.swift SubtitlePanel.swift tests/SubtitlePanelTests.swift -o /tmp/subtitle-tests
import AppKit

@main
struct SubtitlePanelTests {
    static func line(_ id: Int, _ phase: SubtitleLine.Phase = .final, _ target: String = "先定一个小目标。") -> SubtitleLine {
        SubtitleLine(id: id, phase: phase, target: target, source: "Start with a small goal.")
    }

    static func checkProtocol() {
        let payload = #"{"id":42,"phase":"draft","target":"明天\n见。","source":"See you tomorrow."}"#
        let parsed = SubtitleLine.parse(payload, structured: true, index: 7)
        precondition(parsed == SubtitleLine(id: 42, phase: .draft, target: "明天\n见。", source: "See you tomorrow."))
        precondition(SubtitleLine.parse(payload, structured: false, index: 7)?.target == payload)
        precondition(SubtitleLine.parse("plain text", structured: true, index: 8) == nil)
    }

    static func checkUpdates() {
        for limit in [1, 2, 4, 6] {
            var history = SubtitleHistory(limit: limit)
            for id in 1...600 {
                let before = history.visible
                let draft = line(id, .draft, "先定")
                precondition(history.apply(draft))
                precondition(history.visible.last == draft)
                precondition(!history.apply(line(id - 1, .cancel)))
                precondition(history.apply(line(id, .cancel)))
                precondition(history.visible == before)

                precondition(history.apply(draft))
                precondition(history.apply(line(id, .draft, "先定一个")))
                precondition(history.apply(line(id)))
                let after = history.visible
                precondition(after == (before + [line(id)]).suffix(limit))
                // A soft endpoint can be revised. Cancelling that revision restores
                // the previous confirmed translation rather than losing the sentence.
                precondition(history.apply(line(id, .draft, "先定一个小目标，每天")))
                precondition(history.visible.count == after.count)
                precondition(history.apply(line(id, .cancel)))
                precondition(history.visible == after)
            }
            precondition(!history.apply(line(1)))
            precondition(!history.apply(line(1, .draft)))
            precondition(history.apply(line(601, .draft)))
            precondition(history.apply(line(600, .final, "先从小目标开始。")))
            precondition(history.visible.last == line(601, .draft))
            history.clear()
            precondition(history.visible.isEmpty)
        }
    }

    @MainActor
    static func checkLayout() {
        let screen = NSSize(width: 1360, height: 840)
        let lines = (1...6).map { line($0) }
        var value = CaptionAppearance()
        func layout(_ entries: [SubtitleLine]) -> NSRect {
            SubtitleLayout(lines: entries, settings: value, screen: screen).frame
        }
        let initial = layout(lines)
        precondition(abs(initial.midX - screen.width / 2) <= 0.5 && initial.maxY == screen.height - 70)
        value.bilingual = false
        precondition(layout(lines).height < initial.height)
        value.bilingual = true
        for kind in CaptionAppearance.Layout.allCases {
            value.select(kind)
            value.history = 6
            let stack = layout(lines)
            precondition((stack.height > layout([line(1)]).height) == value.isList)
            for anchor in 0...8 {
                value.anchor = anchor
                let box = layout(lines)
                precondition(box.height <= screen.height * 0.45)
                precondition(box.width <= screen.width * value.widthPercent / 100)
                precondition(NSRect(origin: .zero, size: screen).contains(box))
                let x = [box.minX, box.midX, box.maxX][anchor % 3]
                let y = [box.minY, box.midY, box.maxY][anchor / 3]
                precondition(abs(x - [32, screen.width / 2, screen.width - 32][anchor % 3]) <= 0.5)
                let bottom: CGFloat = value.isList ? 32 : 70
                precondition(abs(y - [32, screen.height / 2, screen.height - bottom][anchor / 3]) <= 0.5)
                for offset in [-25.0, -5, 10, 25] {
                    value.verticalOffset = offset
                    let moved = layout(lines)
                    precondition(moved.minX == box.minX && moved.size == box.size)
                    precondition(NSRect(origin: .zero, size: screen).contains(moved))
                    let expected = box.minY - screen.height * offset / 100
                    precondition(moved.minY == min(screen.height - box.height, max(0, expected)))
                }
                value.verticalOffset = 0
                precondition(layout(lines) == box)
            }
        }
    }

    @MainActor
    static func checkNarrowBilingualContinuation() {
        let screen = NSSize(width: 832, height: 460)
        let long = SubtitleLine(id: 2, phase: .draft,
            target: String(repeating: "如果你刚刚开始学英语，可以先挑一个自己感兴趣的话题，每天花十分钟练习，看看能坚持多久。", count: 2),
            source: String(repeating: "If you're just starting to learn English, pick a topic you enjoy and spend ten minutes each day practicing it. ", count: 2))
        let short = SubtitleLine(id: 3, phase: .final, target: "开始。", source: "Start.")
        for kind in CaptionAppearance.Layout.allCases {
            var value = CaptionAppearance()
            value.select(kind)
            value.widthPercent = 20
            value.fontSize = 39
            let box = SubtitleLayout(lines: [line(1), long], settings: value, screen: screen).frame
            precondition(box.width > screen.width * 0.2)
            precondition(box.height <= screen.height * 0.45)
            precondition(NSRect(origin: .zero, size: screen).contains(box))
            // A long older line must not widen the next short one.
            let next = SubtitleLayout(lines: [long, short], settings: value, screen: screen).frame
            precondition(next.width <= screen.width * 0.2)
        }
    }

    @MainActor
    static func checkCanvasRedraw() {
        let screen = NSSize(width: 1360, height: 840)
        var settings = CaptionAppearance()
        settings.bilingual = false
        settings.fontSize = 24
        settings.widthPercent = 66
        settings.opacity = 0.78
        settings.textRGB = 0xdac3ff
        for anchor in 0...8 {
            settings.anchor = anchor
            let entries = [
                line(1, .draft, "找一档"),
                line(1, .final, "找一档你能看的英文电视节目，然后在一年里看两遍。"),
                line(2, .final, "观看全部10集，然后再试着全部重新观看一遍，就这样。"),
                line(3, .final, "我会在早餐前读一页，并把我想记住的每一个新单词都记下来，这样在和朋友们交谈时就能使用它们。"),
            ]
            let layouts = entries.map { SubtitleLayout(lines: [$0], settings: settings, screen: screen) }
            precondition(layouts[0].frame == layouts[1].frame)
            precondition(layouts.last!.frame.height > layouts[0].frame.height)
            precondition(layouts.allSatisfy {
                $0.frame.width == floor(screen.width * 0.66) && $0.frame.minX == layouts[0].frame.minX
            })
            checkTransitions(layouts, column: anchor % 3)
        }
    }

    @MainActor
    static func checkTransitions(_ layouts: [SubtitleLayout], column: Int) {
        let canvas = SubtitleCanvas()
        var previous = layouts.last!
        var widths: [Int] = []
        for next in layouts {
            let size = next.frame.size
            let image = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(size.width * 2),
                                         pixelsHigh: Int(size.height * 2), bitsPerSample: 8, samplesPerPixel: 4,
                                         hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
                                         bytesPerRow: 0, bitsPerPixel: 0)!
            NSGraphicsContext.saveGraphicsState()
            defer { NSGraphicsContext.restoreGraphicsState() }
            let cg = NSGraphicsContext(bitmapImageRep: image)!.cgContext
            NSGraphicsContext.current = NSGraphicsContext(cgContext: cg, flipped: true)
            cg.translateBy(x: 0, y: size.height * 2)
            cg.scaleBy(x: 2, y: -2)
            func pixels() -> Data {
                cg.flush()
                return Data(bytes: image.bitmapData!, count: image.bytesPerPlane)
            }
            let bounds = NSRect(origin: .zero, size: size)
            cg.clear(bounds)
            next.draw()
            let expected = pixels()

            cg.clear(bounds)
            for layout in [previous, next] {
                if canvas.frame.size != layout.frame.size { canvas.setFrameSize(layout.frame.size) }
                canvas.content = layout
                cg.saveGState()
                cg.clip(to: canvas.bounds)
                canvas.draw(canvas.bounds)
                cg.restoreGState()
            }
            precondition(pixels() == expected, "Repaint must match a fresh caption at the new size")
            // The capsule still follows the text and its anchor inside the fixed canvas.
            let columns = 0..<image.pixelsWide
            func visible(_ x: Int) -> Bool {
                image.colorAt(x: x, y: image.pixelsHigh / 2)!.alphaComponent > 0.25
            }
            let left = columns.first(where: visible)!
            let right = columns.last(where: visible)!
            widths.append(right - left + 1)
            let margins = [left, abs(left - (image.pixelsWide - right - 1)), image.pixelsWide - right - 1]
            precondition(margins[column] <= 2)
            precondition(image.colorAt(x: right - 3, y: 3)!.alphaComponent == 0, "Right corner must remain rounded")
            previous = next
        }
        precondition(widths[0] < widths[1])
    }

    @MainActor
    static func main() {
        checkProtocol()
        checkUpdates()
        checkLayout()
        checkNarrowBilingualContinuation()
        checkCanvasRedraw()
        print("Subtitle protocol, history, layout and redraw tests passed")
    }
}
