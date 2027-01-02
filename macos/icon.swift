import AppKit
let args = CommandLine.arguments
let image = NSImage(contentsOfFile: args[1])!
let dir = URL(fileURLWithPath: args[2])
for size in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let n = size * scale
        let pixels = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: n, pixelsHigh: n,
          bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
          colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: pixels)
        let margin = CGFloat(n) * 0.064
        image.draw(in: NSRect(x: 0, y: 0, width: n, height: n).insetBy(dx: margin, dy: margin))
        NSGraphicsContext.restoreGraphicsState()
        let name = "icon_\(size)x\(size)" + (scale == 2 ? "@2x" : "") + ".png"
        try pixels.representation(using: .png, properties: [:])!.write(to: dir.appendingPathComponent(name))
    }
}
