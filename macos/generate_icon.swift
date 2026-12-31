import Cocoa

/// Renders the 1024x1024 macOS AppIcon (Option C: Obsidian Geek Terminal) to the given PNG path.
let outputPath = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "AppIcon-1024.png"
let canvasSize = 1024

guard let rep = NSBitmapImageRep(
    bitmapDataPlanes: nil,
    pixelsWide: canvasSize,
    pixelsHigh: canvasSize,
    bitsPerSample: 8,
    samplesPerPixel: 4,
    hasAlpha: true,
    isPlanar: false,
    colorSpaceName: .deviceRGB,
    bytesPerRow: 0,
    bitsPerPixel: 0
) else {
    fputs("Failed to allocate bitmap context\n", stderr)
    exit(1)
}
rep.size = NSSize(width: canvasSize, height: canvasSize)

NSGraphicsContext.saveGraphicsState()
guard let nsCtx = NSGraphicsContext(bitmapImageRep: rep) else {
    fputs("Failed to create graphics context\n", stderr)
    exit(1)
}
NSGraphicsContext.current = nsCtx
let cg = nsCtx.cgContext
let colorSpace = CGColorSpace(name: CGColorSpace.sRGB)!

func srgb(_ r: CGFloat, _ g: CGFloat, _ b: CGFloat, _ a: CGFloat = 1.0) -> NSColor {
    NSColor(srgbRed: r / 255.0, green: g / 255.0, blue: b / 255.0, alpha: a)
}

// 1. Apple HIG macOS squircle bounds (824x824 centered in 1024x1024)
let cardRect = NSRect(x: 100, y: 100, width: 824, height: 824)
let cardPath = NSBezierPath(roundedRect: cardRect, xRadius: 185, yRadius: 185)

// Drop shadow under squircle
NSGraphicsContext.saveGraphicsState()
let cardShadow = NSShadow()
cardShadow.shadowOffset = NSSize(width: 0, height: -18)
cardShadow.shadowBlurRadius = 36
cardShadow.shadowColor = NSColor.black.withAlphaComponent(0.45)
cardShadow.set()
srgb(15, 15, 18).setFill()
cardPath.fill()
NSGraphicsContext.restoreGraphicsState()

// Squircle obsidian metallic gradient fill (top-left #2C2C32 -> #18181B -> bottom-right #09090B)
NSGraphicsContext.saveGraphicsState()
cardPath.addClip()
let bgGrad = NSGradient(
    colors: [srgb(46, 46, 52), srgb(24, 24, 28), srgb(9, 9, 11)],
    atLocations: [0.0, 0.52, 1.0],
    colorSpace: .sRGB
)!
bgGrad.draw(in: cardRect, angle: -48)

// Subtle top ambient sheen
let sheenGrad = NSGradient(
    colors: [NSColor.white.withAlphaComponent(0.09), NSColor.white.withAlphaComponent(0.0)],
    atLocations: [0.0, 1.0],
    colorSpace: .sRGB
)!
sheenGrad.draw(in: NSRect(x: 100, y: 540, width: 824, height: 384), angle: -90)
NSGraphicsContext.restoreGraphicsState()

// Titanium inner rim stroke
NSGraphicsContext.saveGraphicsState()
let rimPath = NSBezierPath(roundedRect: cardRect.insetBy(dx: 5, dy: 5), xRadius: 181, yRadius: 181)
rimPath.lineWidth = 10
srgb(92, 92, 102, 0.55).setStroke()
rimPath.stroke()
NSGraphicsContext.restoreGraphicsState()

// 2. Inner terminal screen (568x504 centered)
let screenRect = NSRect(x: 228, y: 260, width: 568, height: 504)
let screenPath = NSBezierPath(roundedRect: screenRect, xRadius: 140, yRadius: 140)

// Outer neon halo around terminal border
NSGraphicsContext.saveGraphicsState()
let neonHalo = NSShadow()
neonHalo.shadowOffset = .zero
neonHalo.shadowBlurRadius = 34
neonHalo.shadowColor = srgb(45, 212, 191, 0.34)
neonHalo.set()
srgb(9, 10, 13).setFill()
screenPath.fill()
NSGraphicsContext.restoreGraphicsState()

// Deep obsidian screen interior + subtle radial ambient glow
NSGraphicsContext.saveGraphicsState()
screenPath.addClip()
srgb(8, 10, 13).setFill()
screenRect.fill()
if let radial = CGGradient(
    colorsSpace: colorSpace,
    colors: [
        srgb(34, 211, 238, 0.13).cgColor,
        srgb(52, 211, 153, 0.05).cgColor,
        srgb(8, 10, 13, 0.0).cgColor,
    ] as CFArray,
    locations: [0.0, 0.55, 1.0]
) {
    cg.drawRadialGradient(
        radial,
        startCenter: CGPoint(x: 512, y: 512),
        startRadius: 0,
        endCenter: CGPoint(x: 512, y: 512),
        endRadius: 300,
        options: [.drawsBeforeStartLocation]
    )
}
NSGraphicsContext.restoreGraphicsState()

// Gradient neon ring (#34D399 -> #22D3EE) around screenRect
NSGraphicsContext.saveGraphicsState()
cg.setLineWidth(28)
cg.setLineJoin(.round)
let cgScreenPath = CGPath(
    roundedRect: CGRect(x: 228, y: 260, width: 568, height: 504),
    cornerWidth: 140,
    cornerHeight: 140,
    transform: nil
)
let ringStrokePath = cgScreenPath.copy(
    strokingWithWidth: 28,
    lineCap: .round,
    lineJoin: .round,
    miterLimit: 10
)
cg.addPath(ringStrokePath)
cg.clip()
if let ringGrad = CGGradient(
    colorsSpace: colorSpace,
    colors: [srgb(52, 211, 153).cgColor, srgb(34, 211, 238).cgColor] as CFArray,
    locations: [0.0, 1.0]
) {
    cg.drawLinearGradient(
        ringGrad,
        start: CGPoint(x: 228, y: 764),
        end: CGPoint(x: 796, y: 260),
        options: []
    )
}
NSGraphicsContext.restoreGraphicsState()

// 3. Prompt chevron `>` (#34D399) — Note: Cocoa y-axis goes UP (0 bottom -> 1024 top)
NSGraphicsContext.saveGraphicsState()
let emeraldGlow = NSShadow()
emeraldGlow.shadowOffset = .zero
emeraldGlow.shadowBlurRadius = 22
emeraldGlow.shadowColor = srgb(52, 211, 153, 0.50)
emeraldGlow.set()

let chevron = NSBezierPath()
chevron.lineWidth = 44
chevron.lineCapStyle = .round
chevron.lineJoinStyle = .round
chevron.move(to: NSPoint(x: 344, y: 576))
chevron.line(to: NSPoint(x: 428, y: 508))
chevron.line(to: NSPoint(x: 344, y: 440))
srgb(52, 211, 153).setStroke()
chevron.stroke()

// Top-right status pulse dot (#34D399)
let dotRect = NSRect(x: 646, y: 612, width: 56, height: 56)
srgb(52, 211, 153).setFill()
NSBezierPath(ovalIn: dotRect).fill()
NSGraphicsContext.restoreGraphicsState()

// 4. Prompt underscore `_` (#22D3EE)
NSGraphicsContext.saveGraphicsState()
let cyanGlow = NSShadow()
cyanGlow.shadowOffset = .zero
cyanGlow.shadowBlurRadius = 22
cyanGlow.shadowColor = srgb(34, 211, 238, 0.50)
cyanGlow.set()

let cursorRect = NSRect(x: 482, y: 420, width: 122, height: 42)
let cursorPath = NSBezierPath(roundedRect: cursorRect, xRadius: 21, yRadius: 21)
srgb(34, 211, 238).setFill()
cursorPath.fill()
NSGraphicsContext.restoreGraphicsState()

NSGraphicsContext.restoreGraphicsState()

guard let pngData = rep.representation(using: .png, properties: [:]) else {
    fputs("Failed to encode PNG\n", stderr)
    exit(1)
}
try pngData.write(to: URL(fileURLWithPath: outputPath))
