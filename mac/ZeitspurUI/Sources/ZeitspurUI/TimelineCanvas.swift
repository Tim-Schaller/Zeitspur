import AppKit
import SwiftUI

/// Zeichenfläche des Zeitstrahls (AppKit): eine Spur je Monitor, Blöcke in App-Farbe, Zeitachse, Jetzt-Linie.
/// Zeichnet nur, wenn sich etwas ändert - keine Animation, kein Takt. Wischen verschiebt, Pinch bzw.
/// ⌘-Scrollen zoomt um den Mauszeiger, Klick wählt einen Block, Doppelklick zeigt den ganzen Tag.
final class TimelineCanvasView: NSView {
    struct Content: Equatable {
        var lanes: [Lane] = []
        var dayStart: Int64 = 0
        var dayEnd: Int64 = 0
        var range: ClosedRange<Int64> = 0...1
        var selectedId: Int?
        var nowMs: Int64?
        static func == (a: Content, b: Content) -> Bool {
            a.range == b.range && a.selectedId == b.selectedId && a.nowMs == b.nowMs && a.dayStart == b.dayStart
                && a.lanes.map { $0.blocks } == b.lanes.map { $0.blocks }
        }
    }

    static let axisHeight: CGFloat = 26
    static let laneHeight: CGFloat = 46
    static let laneGap: CGFloat = 8
    static let labelWidth: CGFloat = 88

    var content = Content() {
        didSet { if content != oldValue { needsDisplay = true } }
    }
    var onSelect: ((Block?) -> Void)?
    var onRangeChange: ((ClosedRange<Int64>) -> Void)?
    var onShowWholeDay: (() -> Void)?
    var onStep: ((Int) -> Void)?

    override func keyDown(with event: NSEvent) {
        switch event.keyCode {
        case 123: onStep?(-1)        // ←
        case 124: onStep?(1)         // →
        default: super.keyDown(with: event)
        }
    }

    override var isFlipped: Bool { true }
    override var acceptsFirstResponder: Bool { true }
    override var intrinsicContentSize: NSSize {
        let lanes = CGFloat(max(content.lanes.count, 1))
        return NSSize(width: NSView.noIntrinsicMetric,
                      height: Self.axisHeight + lanes * (Self.laneHeight + Self.laneGap) + Self.laneGap)
    }

    // MARK: Geometrie

    private var plotRect: NSRect {
        NSRect(x: Self.labelWidth, y: 0, width: max(1, bounds.width - Self.labelWidth - 12), height: bounds.height)
    }

    private func x(for ms: Int64) -> CGFloat {
        let r = content.range
        let span = CGFloat(max(1, r.upperBound - r.lowerBound))
        return plotRect.minX + CGFloat(ms - r.lowerBound) / span * plotRect.width
    }

    private func ms(for x: CGFloat) -> Int64 {
        let r = content.range
        let span = CGFloat(max(1, r.upperBound - r.lowerBound))
        return r.lowerBound + Int64((x - plotRect.minX) / plotRect.width * span)
    }

    private func laneRect(_ index: Int) -> NSRect {
        NSRect(x: plotRect.minX, y: Self.axisHeight + Self.laneGap + CGFloat(index) * (Self.laneHeight + Self.laneGap),
               width: plotRect.width, height: Self.laneHeight)
    }

    private func blockRect(_ block: Block, lane: Int) -> NSRect {
        let lr = laneRect(lane)
        let x0 = x(for: block.tsStart)
        let x1 = max(x0 + 3, x(for: block.tsEnd))
        return NSRect(x: x0, y: lr.minY, width: x1 - x0, height: lr.height)
    }

    // MARK: Zeichnen

    override func draw(_ dirtyRect: NSRect) {
        guard content.range.upperBound > content.range.lowerBound else { return }
        drawAxis()
        let labelFont = NSFont.systemFont(ofSize: NSFont.smallSystemFontSize, weight: .medium)
        for (index, lane) in content.lanes.enumerated() {
            let lr = laneRect(index)
            // Spur: ganz zarte Fläche, damit das Glas darüber nicht auf Leere schwebt
            NSColor.quaternaryLabelColor.withAlphaComponent(0.06).setFill()
            NSBezierPath(roundedRect: lr.insetBy(dx: -4, dy: -2), xRadius: 10, yRadius: 10).fill()
            let label = "Monitor \(lane.monitorId)" as NSString
            label.draw(at: NSPoint(x: 14, y: lr.midY - 8),
                       withAttributes: [.font: labelFont, .foregroundColor: NSColor.secondaryLabelColor])
            NSGraphicsContext.saveGraphicsState()
            NSBezierPath(rect: lr.insetBy(dx: -2, dy: -4)).addClip()
            for block in lane.blocks where block.tsEnd >= content.range.lowerBound && block.tsStart <= content.range.upperBound {
                draw(block: block, in: blockRect(block, lane: index))
            }
            NSGraphicsContext.restoreGraphicsState()
        }
        drawNowLine()
    }

    private func drawAxis() {
        let r = content.range
        let span = r.upperBound - r.lowerBound
        let minute: Int64 = 60_000
        let steps: [Int64] = [minute, 2 * minute, 5 * minute, 10 * minute, 15 * minute, 30 * minute, 60 * minute,
                              2 * 60 * minute, 3 * 60 * minute, 6 * 60 * minute]
        let pxPerMs = plotRect.width / CGFloat(max(1, span))
        let step = steps.first { CGFloat($0) * pxPerMs >= 70 } ?? steps.last!
        let tz = Int64(TimeZone.current.secondsFromGMT(for: Date(timeIntervalSince1970: TimeInterval(r.lowerBound) / 1000))) * 1000
        var t = ((r.lowerBound + tz) / step + 1) * step - tz
        let font = NSFont.monospacedDigitSystemFont(ofSize: NSFont.smallSystemFontSize, weight: .regular)
        let lanesBottom = laneRect(max(content.lanes.count - 1, 0)).maxY
        while t < r.upperBound {
            let px = x(for: t).rounded() + 0.5
            NSColor.separatorColor.withAlphaComponent(0.5).setStroke()
            let line = NSBezierPath()
            line.move(to: NSPoint(x: px, y: Self.axisHeight - 4))
            line.line(to: NSPoint(x: px, y: lanesBottom + 2))
            line.lineWidth = 1
            line.setLineDash([2, 3], count: 2, phase: 0)
            line.stroke()
            let text = TimelineStore.clock(t) as NSString
            let size = text.size(withAttributes: [.font: font])
            text.draw(at: NSPoint(x: px - size.width / 2, y: 4),
                      withAttributes: [.font: font, .foregroundColor: NSColor.secondaryLabelColor])
            t += step
        }
    }

    private func draw(block: Block, in rect: NSRect) {
        let selected = block.id == content.selectedId || (content.selectedId.map { block.ids.contains($0) } ?? false)
        let path = NSBezierPath(roundedRect: rect.insetBy(dx: 0.5, dy: 0.5), xRadius: 7, yRadius: 7)
        NSColor(hex: block.color).withAlphaComponent(selected ? 1 : 0.88).setFill()
        path.fill()
        if selected {
            NSColor.controlAccentColor.setStroke()
            path.lineWidth = 2.5
            path.stroke()
        }
        guard rect.width > 34 else { return }
        let textColor = NSColor(hex: block.textColor)
        let inner = rect.insetBy(dx: 8, dy: 5)
        let style = NSMutableParagraphStyle()
        style.lineBreakMode = .byTruncatingTail
        let title = block.windowTitle.isEmpty ? block.appName : block.windowTitle
        (title as NSString).draw(with: NSRect(x: inner.minX, y: inner.minY, width: inner.width, height: 16),
                                 options: [.usesLineFragmentOrigin, .truncatesLastVisibleLine],
                                 attributes: [.font: NSFont.systemFont(ofSize: 12, weight: .semibold),
                                              .foregroundColor: textColor, .paragraphStyle: style])
        if inner.height > 26 {
            (block.appName as NSString).draw(with: NSRect(x: inner.minX, y: inner.minY + 17, width: inner.width, height: 15),
                                             options: [.usesLineFragmentOrigin, .truncatesLastVisibleLine],
                                             attributes: [.font: NSFont.systemFont(ofSize: 11),
                                                          .foregroundColor: textColor.withAlphaComponent(0.8),
                                                          .paragraphStyle: style])
        }
    }

    private func drawNowLine() {
        guard let now = content.nowMs, content.range.contains(now), !content.lanes.isEmpty else { return }
        let px = x(for: now).rounded() + 0.5
        NSColor.systemRed.setStroke()
        let line = NSBezierPath()
        line.move(to: NSPoint(x: px, y: Self.axisHeight - 2))
        line.line(to: NSPoint(x: px, y: laneRect(content.lanes.count - 1).maxY + 4))
        line.lineWidth = 1.5
        line.stroke()
        NSColor.systemRed.setFill()
        NSBezierPath(ovalIn: NSRect(x: px - 3.5, y: Self.axisHeight - 6, width: 7, height: 7)).fill()
    }

    // MARK: Bedienung

    private func block(at point: NSPoint) -> Block? {
        for (index, lane) in content.lanes.enumerated() where laneRect(index).insetBy(dx: 0, dy: -2).contains(point) {
            return lane.blocks.last { blockRect($0, lane: index).insetBy(dx: -2, dy: 0).contains(point) }
        }
        return nil
    }

    override func mouseDown(with event: NSEvent) {
        window?.makeFirstResponder(self)     // danach steuern die Pfeiltasten die Auswahl
        let point = convert(event.locationInWindow, from: nil)
        if event.clickCount == 2 {
            onShowWholeDay?()
            return
        }
        onSelect?(block(at: point))
    }

    override func scrollWheel(with event: NSEvent) {
        if event.modifierFlags.contains(.command) {
            zoom(by: exp(-event.scrollingDeltaY / 120), around: convert(event.locationInWindow, from: nil).x)
            return
        }
        // Wischen verschiebt - waagerecht wie senkrecht (die Spuren passen ohnehin aufs Fenster)
        let delta = abs(event.scrollingDeltaX) > abs(event.scrollingDeltaY) ? event.scrollingDeltaX : event.scrollingDeltaY
        let r = content.range
        let msPerPx = CGFloat(r.upperBound - r.lowerBound) / plotRect.width
        let shift = Int64(-delta * msPerPx * (event.hasPreciseScrollingDeltas ? 1 : 8))
        setRange((r.lowerBound + shift)...(r.upperBound + shift))
    }

    override func magnify(with event: NSEvent) {
        zoom(by: 1 / (1 + event.magnification), around: convert(event.locationInWindow, from: nil).x)
    }

    private func zoom(by factor: CGFloat, around px: CGFloat) {
        let r = content.range
        let anchor = ms(for: px)
        let span = CGFloat(r.upperBound - r.lowerBound) * factor
        let clamped = min(max(span, 2 * 60_000), 26 * 3_600_000)
        let share = (px - plotRect.minX) / plotRect.width
        let start = anchor - Int64(clamped * share)
        setRange(start...(start + Int64(clamped)))
    }

    private func setRange(_ proposed: ClosedRange<Int64>) {
        let hour: Int64 = 3_600_000
        let lo = content.dayStart - hour, hi = content.dayEnd + hour
        var start = proposed.lowerBound, end = proposed.upperBound
        if start < lo { end += lo - start; start = lo }
        if end > hi { start -= end - hi; end = hi }
        content.range = max(lo, start)...end
        onRangeChange?(content.range)
    }
}

/// SwiftUI-Hülle der Zeichenfläche.
struct TimelineCanvas: NSViewRepresentable {
    var content: TimelineCanvasView.Content
    var onSelect: (Block?) -> Void
    var onRangeChange: (ClosedRange<Int64>) -> Void
    var onShowWholeDay: () -> Void
    var onStep: (Int) -> Void

    func makeNSView(context: Context) -> TimelineCanvasView {
        let view = TimelineCanvasView()
        view.setContentHuggingPriority(.defaultLow, for: .horizontal)
        return view
    }

    func updateNSView(_ view: TimelineCanvasView, context: Context) {
        view.onSelect = onSelect
        view.onRangeChange = onRangeChange
        view.onShowWholeDay = onShowWholeDay
        view.onStep = onStep
        let lanesChanged = view.content.lanes.count != content.lanes.count
        view.content = content
        if lanesChanged { view.invalidateIntrinsicContentSize() }
    }
}
