import AppKit
import SwiftUI

/// Eine Zeile des Zeitstrahls: Ereignisse eines Plugins (Termine, Gespräche …), die Standort-Spur oder ein Monitor.
enum TimelineRow: Equatable {
    case events(name: String, events: [DayEvent])
    case places([LocationSegment])
    case monitor(Lane)

    var height: CGFloat {
        if case .monitor = self { return 42 }
        return 24
    }

    var label: String {
        switch self {
        case .events(let name, _): return name
        case .places: return "Orte"
        case .monitor(let lane): return "Monitor \(lane.monitorId)"
        }
    }

    var symbol: String {
        switch self {
        case .places: return "mappin.and.ellipse"
        case .monitor: return "display"
        case .events(let name, _):
            return ["Termine": "calendar", "Gespräche": "phone.fill", "Mails": "envelope.fill",
                    "Mitteilungen": "bell.fill", "Web": "globe", "Entwicklung": "chevron.left.forwardslash.chevron.right",
                    "PC": "desktopcomputer"][name] ?? "circle.grid.2x2"
        }
    }

    static func == (a: TimelineRow, b: TimelineRow) -> Bool {
        switch (a, b) {
        case let (.events(n1, e1), .events(n2, e2)): return n1 == n2 && e1 == e2
        case let (.places(s1), .places(s2)): return s1 == s2
        case let (.monitor(l1), .monitor(l2)): return l1.monitorId == l2.monitorId && l1.blocks == l2.blocks
        default: return false
        }
    }
}

/// Was gerade gewählt ist - für Ring und Inspector.
enum TimelinePick: Equatable {
    case block(Block)
    case event(DayEvent)
    case place(Int)
}

/// Zeichenfläche des Zeitstrahls (AppKit): Ereignis-Zeilen, Standort-Spur, eine Spur je Monitor, Zeitachse,
/// Jetzt-Linie. Zeichnet nur, wenn sich etwas ändert - keine Animation, kein Takt. Wischen verschiebt, Pinch bzw.
/// ⌘-Scrollen zoomt um den Mauszeiger, Klick wählt, Doppelklick zeigt den ganzen Tag, Pfeiltasten springen.
final class TimelineCanvasView: NSView {
    struct Content: Equatable {
        var rows: [TimelineRow] = []
        var dayStart: Int64 = 0
        var dayEnd: Int64 = 0
        var range: ClosedRange<Int64> = 0...1
        var selectedBlockId: Int?
        var selectedEventId: Int?
        var selectedPlace: Int?
        var nowMs: Int64?
        /// Hervorgehobene App ("Meistbenutzt"): alles andere gedämpft.
        var highlightApp: String?
    }

    /// Schmaler als das, und ein Block geht in einem Farbband der vorherrschenden App auf.
    static let minBlockWidth: CGFloat = 6

    static let axisHeight: CGFloat = 28
    static let rowGap: CGFloat = 6
    static let labelWidth: CGFloat = 112

    static func height(for rows: [TimelineRow]) -> CGFloat {
        axisHeight + rowGap + rows.reduce(0) { $0 + $1.height + rowGap }
    }

    var content = Content() {
        didSet { if content != oldValue { needsDisplay = true } }
    }
    var onPick: ((TimelinePick?) -> Void)?
    var onRangeChange: ((ClosedRange<Int64>) -> Void)?
    var onShowWholeDay: (() -> Void)?
    var onStep: ((Int) -> Void)?
    private var hovered: TimelinePick? {
        didSet { if hovered != oldValue { needsDisplay = true } }
    }

    override var isFlipped: Bool { true }
    override var acceptsFirstResponder: Bool { true }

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

    private func rowRects() -> [NSRect] {
        var y = Self.axisHeight + Self.rowGap
        return content.rows.map { row in
            defer { y += row.height + Self.rowGap }
            return NSRect(x: plotRect.minX, y: y, width: plotRect.width, height: row.height)
        }
    }

    private func span(_ start: Int64, _ end: Int64, in row: NSRect, minWidth: CGFloat = 3) -> NSRect {
        let x0 = x(for: start)
        return NSRect(x: x0, y: row.minY, width: max(minWidth, x(for: end) - x0), height: row.height)
    }

    // MARK: Zeichnen

    override func draw(_ dirtyRect: NSRect) {
        guard content.range.upperBound > content.range.lowerBound else { return }
        let rects = rowRects()
        drawAxis(bottom: rects.last?.maxY ?? Self.axisHeight)
        for (row, rect) in zip(content.rows, rects) {
            drawLabel(row, in: rect)
            NSColor.labelColor.withAlphaComponent(0.045).setFill()
            NSBezierPath(roundedRect: rect.insetBy(dx: -4, dy: -2), xRadius: 8, yRadius: 8).fill()
            NSGraphicsContext.saveGraphicsState()
            NSBezierPath(rect: rect.insetBy(dx: -4, dy: -6)).addClip()
            switch row {
            case .monitor(let lane):
                drawMonitorLane(lane, in: rect)
            case .events(_, let events):
                for event in events where visible(event.tsStart, event.tsEnd) {
                    let r = span(event.tsStart, max(event.tsEnd, event.tsStart + 60_000), in: rect, minWidth: 4)
                    drawPill(r, color: NSColor(hex: event.color), selected: content.selectedEventId == event.id,
                             hovered: hovered == .event(event))
                    drawText(title: event.subject, subtitle: nil, selected: content.selectedEventId == event.id, in: r)
                }
            case .places(let segments):
                for (index, seg) in segments.enumerated() where visible(seg.tsStart, seg.tsEnd) {
                    let r = span(seg.tsStart, seg.tsEnd, in: rect, minWidth: 2)
                    drawPill(r, color: NSColor(hex: seg.colorHex), selected: content.selectedPlace == index,
                             hovered: hovered == .place(index), hatched: seg.kind == "unknown" || seg.fullyInferred)
                    if !seg.fullyInferred {
                        for pair in seg.inferred where pair.count == 2 {
                            hatch(span(max(pair[0], seg.tsStart), min(pair[1], seg.tsEnd), in: r, minWidth: 0))
                        }
                    }
                    drawText(title: placeLabel(seg, width: r.width), subtitle: nil, selected: content.selectedPlace == index, in: r)
                }
            }
            NSGraphicsContext.restoreGraphicsState()
        }
        drawNowLine(bottom: rects.last?.maxY ?? Self.axisHeight)
    }

    /// Eine Monitor-Spur: Breite Blöcke einzeln mit Titel; schmale (über den ganzen Tag gezoomt sind das fast alle)
    /// gehen in ruhigen Farbbändern auf - je Spalte (12 Pixel, über den ganzen Tag gut 6 Minuten) die App mit dem
    /// größten Anteil, gleiche Nachbarn verschmolzen, feine Fuge zwischen den Bändern. Sonst entstünde bei einem
    /// echten Tag mit Hunderten Fensterwechseln ein Strichcode. Hineinzoomen zeigt die einzelnen Blöcke.
    private func drawMonitorLane(_ lane: Lane, in rect: NSRect) {
        let highlight = content.highlightApp
        func dimmed(_ app: String) -> Bool { highlight != nil && highlight != app }
        let bucket: CGFloat = 12
        let count = Int((rect.width / bucket).rounded(.up)) + 1
        var weights = [[String: CGFloat]](repeating: [:], count: count)
        var colors: [String: String] = [:]
        var wide: [Block] = []
        for block in lane.blocks where visible(block.tsStart, block.tsEnd) {
            let r = span(block.tsStart, max(block.tsEnd, block.tsStart), in: rect, minWidth: 0)
            if r.width >= Self.minBlockWidth {
                wide.append(block)
                continue
            }
            colors[block.appName] = block.color
            let start = max(r.minX, rect.minX), end = min(max(r.maxX, r.minX + 1), rect.maxX)
            var b = Int((start - rect.minX) / bucket)
            while b < count, CGFloat(b) * bucket + rect.minX < end {
                let lo = max(start, rect.minX + CGFloat(b) * bucket), hi = min(end, rect.minX + CGFloat(b + 1) * bucket)
                if hi > lo { weights[b][block.appName, default: 0] += hi - lo }
                b += 1
            }
        }
        // Bänder: vorherrschende App je Spalte (mind. ein Drittel belegt), gleiche Nachbarn zusammen
        var runStart = -1
        var runApp = ""
        func flush(_ endIndex: Int) {
            guard runStart >= 0, let hex = colors[runApp] else { return }
            let r = NSRect(x: rect.minX + CGFloat(runStart) * bucket, y: rect.minY,
                           width: CGFloat(endIndex - runStart) * bucket - 1.5, height: rect.height)
            drawPill(r, color: NSColor(hex: hex), selected: false, hovered: false, dimmed: dimmed(runApp))
            if r.width > 70, !dimmed(runApp) {
                drawText(title: displayName(runApp), subtitle: nil, selected: false, in: r)
            }
        }
        for (index, column) in weights.enumerated() {
            let total = column.values.reduce(0, +)
            let app = total >= bucket / 4 ? (column.max { $0.value < $1.value }?.key ?? "") : ""
            if app != runApp {
                flush(index)
                runStart = app.isEmpty ? -1 : index
                runApp = app
            }
        }
        flush(count)
        // Breite Blöcke einzeln obenauf
        for block in wide {
            let picked = content.selectedBlockId.map { block.id == $0 || block.ids.contains($0) } ?? false
            let r = span(block.tsStart, block.tsEnd, in: rect)
            drawPill(r, color: NSColor(hex: block.color), selected: picked, hovered: hovered == .block(block),
                     dimmed: dimmed(block.appName))
            if !dimmed(block.appName) {
                drawText(title: block.windowTitle.isEmpty ? displayName(block.appName) : block.windowTitle,
                         subtitle: displayName(block.appName), selected: picked, in: r)
            }
        }
        // Gewählter schmaler Block: Markierung über dem Band, damit man sieht, wo man ist
        if let id = content.selectedBlockId,
           let block = lane.blocks.first(where: { $0.id == id || $0.ids.contains(id) }),
           !wide.contains(where: { $0.id == block.id }), visible(block.tsStart, block.tsEnd) {
            let r = span(block.tsStart, max(block.tsEnd, block.tsStart), in: rect, minWidth: 0)
            let mark = NSRect(x: r.midX - 3, y: rect.minY - 3, width: 6, height: rect.height + 6)
            NSColor.controlAccentColor.setStroke()
            let path = NSBezierPath(roundedRect: mark, xRadius: 3, yRadius: 3)
            path.lineWidth = 2.5
            path.stroke()
        }
    }

    private func visible(_ start: Int64, _ end: Int64) -> Bool {
        end >= content.range.lowerBound && start <= content.range.upperBound
    }

    private func drawLabel(_ row: TimelineRow, in rect: NSRect) {
        let font = NSFont.systemFont(ofSize: NSFont.smallSystemFontSize, weight: .semibold)
        if let symbol = NSImage(systemSymbolName: row.symbol, accessibilityDescription: nil)?
            .withSymbolConfiguration(.init(pointSize: 12, weight: .medium)) {
            symbol.isTemplate = true
            let tinted = NSImage(size: symbol.size, flipped: false) { r in
                symbol.draw(in: r)
                NSColor.secondaryLabelColor.set()
                r.fill(using: .sourceAtop)
                return true
            }
            let side: CGFloat = 16
            tinted.draw(in: NSRect(x: 4, y: rect.midY - side / 2, width: side, height: side * symbol.size.height / max(1, symbol.size.width)),
                        from: .zero, operation: .sourceOver, fraction: 1, respectFlipped: true, hints: nil)
        }
        (row.label as NSString).draw(at: NSPoint(x: 26, y: rect.midY - 8),
                                     withAttributes: [.font: font, .foregroundColor: NSColor.secondaryLabelColor])
    }

    private func drawAxis(bottom: CGFloat) {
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
        while t < r.upperBound {
            let px = x(for: t).rounded() + 0.5
            NSColor.separatorColor.withAlphaComponent(0.5).setStroke()
            let line = NSBezierPath()
            line.move(to: NSPoint(x: px, y: Self.axisHeight - 4))
            line.line(to: NSPoint(x: px, y: bottom + 2))
            line.lineWidth = 1
            line.setLineDash([2, 3], count: 2, phase: 0)
            line.stroke()
            let text = TimelineStore.clock(t) as NSString
            let size = text.size(withAttributes: [.font: font])
            let labelRect = NSRect(x: px - size.width / 2, y: 4, width: size.width, height: size.height)
            if !(nowPillRect()?.insetBy(dx: -6, dy: 0).intersects(labelRect) ?? false) {
                text.draw(at: labelRect.origin, withAttributes: [.font: font, .foregroundColor: NSColor.secondaryLabelColor])
            }
            t += step
        }
    }

    /// Ein Element wie ein Termin im Kalender von macOS: flache, durchscheinende Fläche in der Farbe, links ein
    /// schmaler Farbstreifen. Gewählt: satt gefüllt. Kein Verlauf, kein Glanz, kein Schatten.
    private func drawPill(_ rect: NSRect, color base: NSColor, selected: Bool, hovered: Bool, hatched: Bool = false,
                          dimmed: Bool = false) {
        if dimmed {
            let shape = rect.insetBy(dx: 0.5, dy: 0)
            base.withAlphaComponent(0.12).setFill()
            NSBezierPath(roundedRect: shape, xRadius: min(6, shape.width / 2), yRadius: min(6, shape.width / 2)).fill()
            return
        }
        let shape = rect.insetBy(dx: 0.5, dy: 0)
        let radius = min(6, shape.width / 2)
        let path = NSBezierPath(roundedRect: shape, xRadius: radius, yRadius: radius)
        if selected {
            base.setFill()
            path.fill()
        } else if shape.width < 7 {
            base.withAlphaComponent(hovered ? 1 : 0.9).setFill()   // schmal: nur die Farbe, ein Streifen trägt nichts
            path.fill()
        } else {
            base.withAlphaComponent(hovered ? 0.58 : 0.42).setFill()
            path.fill()
            NSGraphicsContext.saveGraphicsState()
            path.addClip()
            base.setFill()
            NSRect(x: shape.minX, y: shape.minY, width: 3, height: shape.height).fill()
            NSGraphicsContext.restoreGraphicsState()
        }
        if hatched {
            NSGraphicsContext.saveGraphicsState()
            path.addClip()
            hatch(shape)
            NSGraphicsContext.restoreGraphicsState()
        }
    }

    /// Schraffur für erschlossene Abschnitte (keine Messung, nur aus davor und danach geschlossen).
    private func hatch(_ rect: NSRect) {
        guard rect.width >= 2 else { return }
        NSGraphicsContext.saveGraphicsState()
        NSBezierPath(rect: rect).addClip()
        NSColor.white.withAlphaComponent(0.18).setStroke()
        let lines = NSBezierPath()
        var x = rect.minX - rect.height
        while x < rect.maxX {
            lines.move(to: NSPoint(x: x, y: rect.maxY))
            lines.line(to: NSPoint(x: x + rect.height, y: rect.minY))
            x += 6
        }
        lines.lineWidth = 1
        lines.stroke()
        NSGraphicsContext.restoreGraphicsState()
    }

    private func drawText(title: String, subtitle: String?, selected: Bool, in rect: NSRect) {
        guard rect.width > 40 else { return }
        let style = NSMutableParagraphStyle()
        style.lineBreakMode = .byTruncatingTail
        let small = rect.height < 32
        let inner = NSRect(x: rect.minX + 9, y: rect.minY + (small ? 0 : 5), width: rect.width - 14,
                           height: rect.height - (small ? 0 : 10))
        let primary: NSColor = selected ? .white : .labelColor
        let secondary: NSColor = selected ? NSColor.white.withAlphaComponent(0.8) : .secondaryLabelColor
        let titleY = small ? rect.midY - 7.5 : inner.minY
        (title as NSString).draw(with: NSRect(x: inner.minX, y: titleY, width: inner.width, height: 16),
                                 options: [.usesLineFragmentOrigin, .truncatesLastVisibleLine],
                                 attributes: [.font: NSFont.systemFont(ofSize: 11, weight: .semibold),
                                              .foregroundColor: primary, .paragraphStyle: style])
        if let subtitle, inner.height > 26 {
            (subtitle as NSString).draw(with: NSRect(x: inner.minX, y: inner.minY + 15, width: inner.width, height: 15),
                                        options: [.usesLineFragmentOrigin, .truncatesLastVisibleLine],
                                        attributes: [.font: NSFont.systemFont(ofSize: 11),
                                                     .foregroundColor: secondary, .paragraphStyle: style])
        }
    }

    /// Beschriftung eines Ortsabschnitts, die in die Breite passt (wie in der Webseite).
    private func placeLabel(_ seg: LocationSegment, width: CGFloat) -> String {
        let dur = seg.durationLabel
        let candidates: [String]
        switch seg.kind {
        case "stay": candidates = ["\(seg.span) \(seg.label)", seg.label]
        case "trip":
            let icon = seg.modeIcon.isEmpty ? "" : seg.modeIcon + " "
            candidates = [seg.to.map { "\(icon)\(dur) → \($0)" } ?? "", "\(icon)\(dur)", dur]
        default: candidates = ["Ort unbekannt", "?"]
        }
        let font = NSFont.systemFont(ofSize: 11, weight: .semibold)
        return candidates.first { !$0.isEmpty && ($0 as NSString).size(withAttributes: [.font: font]).width + 18 <= width } ?? ""
    }

    /// Wo die Kapsel "Jetzt 14:23" steht (für die Achse, die dort keine Uhrzeit schreibt).
    private func nowPillRect() -> NSRect? {
        guard let now = content.nowMs, content.range.contains(now), !content.rows.isEmpty else { return nil }
        let px = x(for: now).rounded() + 0.5
        let size = ("Jetzt \(TimelineStore.clock(now))" as NSString)
            .size(withAttributes: [.font: NSFont.systemFont(ofSize: 10.5, weight: .bold)])
        let width = size.width + 14
        let x0 = min(max(px - width / 2, plotRect.minX), plotRect.maxX - width)   // nie über den Rand hinaus
        return NSRect(x: x0, y: 1, width: width, height: size.height + 4)
    }

    private func drawNowLine(bottom: CGFloat) {
        guard let now = content.nowMs, content.range.contains(now), !content.rows.isEmpty else { return }
        let px = x(for: now).rounded() + 0.5
        NSColor.systemRed.setStroke()
        let line = NSBezierPath()
        line.move(to: NSPoint(x: px, y: Self.axisHeight - 2))
        line.line(to: NSPoint(x: px, y: bottom + 4))
        line.lineWidth = 2
        line.stroke()
        let text = "Jetzt \(TimelineStore.clock(now))" as NSString
        let font = NSFont.systemFont(ofSize: 10.5, weight: .bold)
        guard let pill = nowPillRect() else { return }
        NSColor.systemRed.setFill()
        NSBezierPath(roundedRect: pill, xRadius: pill.height / 2, yRadius: pill.height / 2).fill()
        text.draw(at: NSPoint(x: pill.minX + 7, y: pill.minY + 2), withAttributes: [.font: font, .foregroundColor: NSColor.white])
    }

    // MARK: Bedienung

    private func pick(at point: NSPoint) -> TimelinePick? {
        for (row, rect) in zip(content.rows, rowRects()) where rect.insetBy(dx: 0, dy: -3).contains(point) {
            switch row {
            case .monitor(let lane):
                // Der Block zur Uhrzeit unter dem Zeiger; in Bändern (schmale Blöcke) der nächstgelegene
                let t = ms(for: point.x)
                let tolerance = Int64(4 * CGFloat(content.range.upperBound - content.range.lowerBound) / plotRect.width)
                let near = lane.blocks.filter { $0.tsStart - tolerance <= t && t <= max($0.tsEnd, $0.tsStart) + tolerance }
                let hit = near.min { abs(($0.tsStart + $0.tsEnd) / 2 - t) < abs(($1.tsStart + $1.tsEnd) / 2 - t) }
                return hit.map { .block($0) }
            case .events(_, let events):
                return events.last {
                    span($0.tsStart, max($0.tsEnd, $0.tsStart + 60_000), in: rect, minWidth: 4).insetBy(dx: -2, dy: 0).contains(point)
                }.map { .event($0) }
            case .places(let segments):
                return segments.indices.last { span(segments[$0].tsStart, segments[$0].tsEnd, in: rect, minWidth: 2).contains(point) }
                    .map { .place($0) }
            }
        }
        return nil
    }

    private func tooltip(for pick: TimelinePick) -> String {
        switch pick {
        case .block(let b):
            let title = b.windowTitle.isEmpty ? displayName(b.appName) : b.windowTitle
            return "\(title)\n\(displayName(b.appName)) · \(TimelineStore.clock(b.tsStart)) – \(TimelineStore.clock(b.tsEnd))"
        case .event(let e):
            var lines = ["\(e.sourceLabel)\(e.categoryLabel.map { $0.isEmpty ? "" : " · \($0)" } ?? "")", e.subject,
                         "\(e.startLabel)–\(e.endLabel) · \(e.durationLabel)"]
            if let location = e.location, !location.isEmpty { lines.append("Ort: \(location)") }
            return lines.joined(separator: "\n")
        case .place(let i):
            guard case .places(let segs)? = content.rows.first(where: { if case .places = $0 { return true }; return false }),
                  segs.indices.contains(i) else { return "" }
            let s = segs[i]
            let title = s.kind == "trip" ? "\(s.label)\(s.route.map { " \($0)" } ?? "")" : s.kind == "stay" ? s.label : "Ort unbekannt"
            return "\(title)\n\(s.span) · \(s.durationLabel)"
        }
    }

    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        trackingAreas.forEach(removeTrackingArea)
        addTrackingArea(NSTrackingArea(rect: bounds, options: [.mouseMoved, .mouseEnteredAndExited, .activeInKeyWindow,
                                                                .inVisibleRect], owner: self))
    }

    override func mouseMoved(with event: NSEvent) {
        let found = pick(at: convert(event.locationInWindow, from: nil))
        hovered = found
        toolTip = found.map(tooltip(for:))
    }

    override func mouseExited(with event: NSEvent) {
        hovered = nil
        toolTip = nil
    }

    override func mouseDown(with event: NSEvent) {
        window?.makeFirstResponder(self)     // danach steuern die Pfeiltasten die Auswahl
        if event.clickCount == 2 {
            onShowWholeDay?()
            return
        }
        onPick?(pick(at: convert(event.locationInWindow, from: nil)))
    }

    override func keyDown(with event: NSEvent) {
        switch event.keyCode {
        case 123: onStep?(-1)        // ←
        case 124: onStep?(1)         // →
        default: super.keyDown(with: event)
        }
    }

    override func scrollWheel(with event: NSEvent) {
        if event.modifierFlags.contains(.command) {
            zoom(by: exp(-event.scrollingDeltaY / 120), around: convert(event.locationInWindow, from: nil).x)
            return
        }
        // Waagerechtes Wischen verschiebt; senkrechtes gehört der umgebenden Liste (nach unten scrollen)
        guard abs(event.scrollingDeltaX) > abs(event.scrollingDeltaY) else {
            nextResponder?.scrollWheel(with: event)
            return
        }
        let r = content.range
        let msPerPx = CGFloat(r.upperBound - r.lowerBound) / plotRect.width
        let shift = Int64(-event.scrollingDeltaX * msPerPx * (event.hasPreciseScrollingDeltas ? 1 : 8))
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
    var onPick: (TimelinePick?) -> Void
    var onRangeChange: (ClosedRange<Int64>) -> Void
    var onShowWholeDay: () -> Void
    var onStep: (Int) -> Void

    func makeNSView(context: Context) -> TimelineCanvasView {
        let view = TimelineCanvasView()
        view.setContentHuggingPriority(.defaultLow, for: .horizontal)
        return view
    }

    func updateNSView(_ view: TimelineCanvasView, context: Context) {
        view.onPick = onPick
        view.onRangeChange = onRangeChange
        view.onShowWholeDay = onShowWholeDay
        view.onStep = onStep
        view.content = content
    }
}
