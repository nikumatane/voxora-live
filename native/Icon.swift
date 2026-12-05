// Build asset only. Run with: swift native/Icon.swift <path/to/AppIcon.icns>
import AppKit

private func drawMark() {
    let tile = NSBezierPath(roundedRect: NSRect(x: 12, y: 12, width: 104, height: 104),
                            xRadius: 24, yRadius: 24)
    let blue = NSColor(srgbRed: 0.10, green: 0.61, blue: 1, alpha: 1)
    let indigo = NSColor(srgbRed: 0.29, green: 0.26, blue: 0.94, alpha: 1)
    let purple = NSColor(srgbRed: 0.65, green: 0.28, blue: 0.96, alpha: 1)
    NSGradient(colors: [blue, indigo, purple])!.draw(in: tile, angle: -55)

    let bubble = NSBezierPath(roundedRect: NSRect(x: 25, y: 39, width: 78, height: 57),
                              xRadius: 18, yRadius: 18)
    bubble.move(to: NSPoint(x: 43, y: 39))
    bubble.curve(to: NSPoint(x: 40, y: 29), controlPoint1: NSPoint(x: 43, y: 35),
                 controlPoint2: NSPoint(x: 42, y: 33))
    bubble.curve(to: NSPoint(x: 62, y: 39), controlPoint1: NSPoint(x: 38, y: 24),
                 controlPoint2: NSPoint(x: 53, y: 30))
    bubble.close()

    // Punch the waveform through the speech bubble to reveal the tile gradient.
    bubble.windingRule = .evenOdd
    for (index, height) in [14.0, 36, 21, 32, 13].enumerated() {
        let bar = NSRect(x: 36 + 12 * CGFloat(index), y: 67.5 - height / 2, width: 8, height: height)
        bubble.appendRoundedRect(bar, xRadius: 4, yRadius: 4)
    }
    NSColor.white.setFill()
    bubble.fill()
}

guard CommandLine.arguments.count == 2 else {
    fatalError("Usage: swift native/Icon.swift <path/to/AppIcon.icns>")
}
let output = URL(fileURLWithPath: CommandLine.arguments[1])
let sizes = [16, 32, 128, 256, 512]
guard let destination = CGImageDestinationCreateWithURL(
    output as CFURL, "com.apple.icns" as CFString, sizes.count * 2, nil
) else { fatalError("Cannot write \(output.path)") }

for size in sizes {
    for scale in [1, 2] {
        let pixels = size * scale
        let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels,
                                      bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true,
                                      isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0,
                                      bitsPerPixel: 0)!
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: bitmap)
        let factor = CGFloat(pixels) / 128
        NSGraphicsContext.current!.cgContext.scaleBy(x: factor, y: factor)
        drawMark()
        NSGraphicsContext.restoreGraphicsState()
        // ImageIO distinguishes Retina representations by their resolution.
        let metadata = [kCGImagePropertyDPIWidth: 72 * scale, kCGImagePropertyDPIHeight: 72 * scale]
        CGImageDestinationAddImage(destination, bitmap.cgImage!, metadata as CFDictionary)
    }
}
if !CGImageDestinationFinalize(destination) { fatalError("Could not encode \(output.path)") }
