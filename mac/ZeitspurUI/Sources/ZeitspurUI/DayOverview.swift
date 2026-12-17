import AppKit
import Charts
import SwiftUI

// MARK: - Hintergrund und Karten

/// Ruhiger Farbschimmer aus den Programmfarben des Tages - gibt dem Glas darüber etwas zu brechen.
/// Statisch: wird nur neu gezeichnet, wenn sich die Farben ändern (kein Takt, keine Animation).
struct DayBackdrop: View {
    let colors: [String]

    var body: some View {
        GeometryReader { geo in
            let w = geo.size.width, h = geo.size.height
            let spots: [(CGFloat, CGFloat, CGFloat)] = [(0.18, 0.12, 0.55), (0.82, 0.22, 0.5), (0.45, 0.72, 0.6),
                                                        (0.9, 0.85, 0.45)]
            ZStack {
                ForEach(Array(zip(spots.indices, spots)), id: \.0) { index, spot in
                    let color = colors.isEmpty ? NSColor.controlAccentColor
                        : NSColor(hex: colors[index % colors.count])
                    Circle()
                        .fill(Color(nsColor: color))
                        .frame(width: w * spot.2, height: w * spot.2)
                        .position(x: w * spot.0, y: h * spot.1)
                }
            }
            .blur(radius: 90)
            .opacity(0.24)
        }
        .ignoresSafeArea()
        .allowsHitTesting(false)
        .drawingGroup()
    }
}

/// Glaskarte für einen Abschnitt der Tagesansicht.
struct GlassCard<Content: View, Accessory: View>: View {
    var title: String?
    var systemImage: String?
    @ViewBuilder var content: Content
    @ViewBuilder var accessory: Accessory

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if let title {
                HStack {
                    Label(title, systemImage: systemImage ?? "circle")
                        .font(.headline)
                        .labelStyle(.titleAndIcon)
                        .foregroundStyle(.primary)
                    Spacer()
                    accessory
                }
            }
            content
        }
        .padding(18)
        .frame(maxWidth: .infinity, alignment: .leading)
        .glassEffect(.regular, in: .rect(cornerRadius: 22))
    }
}

extension GlassCard where Accessory == EmptyView {
    init(title: String?, systemImage: String?, @ViewBuilder content: () -> Content) {
        self.init(title: title, systemImage: systemImage, content: content, accessory: { EmptyView() })
    }
}

// MARK: - Kennzahlen

struct StatTiles: View {
    let day: Day
    let appCount: Int

    var body: some View {
        GlassEffectContainer(spacing: 14) {
            HStack(spacing: 14) {
                tile("Aktive Zeit", value: TimelineStore.durationText(ms: day.activeMs), symbol: "clock.fill", tint: .blue)
                tile("Einträge", value: "\(day.totalEntries)", symbol: "photo.stack.fill", tint: .purple)
                tile("Programme", value: "\(appCount)", symbol: "square.grid.2x2.fill", tint: .orange)
                if let first = day.firstMs, let last = day.lastMs {
                    tile("Zeitraum", value: "\(TimelineStore.clock(first)) – \(TimelineStore.clock(last))",
                         symbol: "sunrise.fill", tint: .pink)
                }
            }
        }
    }

    private func tile(_ title: String, value: String, symbol: String, tint: Color) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Label(title, systemImage: symbol)
                .font(.subheadline.weight(.medium))
                .foregroundStyle(tint)
            Text(value)
                .font(.system(.title, design: .rounded).weight(.bold))
                .monospacedDigit()
                .lineLimit(1)
                .minimumScaleFactor(0.7)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .glassEffect(.regular, in: .rect(cornerRadius: 18))
    }
}

// MARK: - Tagesverlauf

struct HourlyChart: View {
    let slices: [HourSlice]

    var body: some View {
        // Kategorien "08", "09" ... in Tagesreihenfolge; leere Stunden bleiben als Lücke sichtbar
        let sorted = slices.sorted { ($0.hour, $1.minutes) < ($1.hour, $0.minutes) }
        Chart(sorted) { slice in
            BarMark(x: .value("Stunde", String(format: "%02d", slice.hour)), y: .value("Minuten", slice.minutes),
                    width: .ratio(0.72))
                .foregroundStyle(Color(nsColor: NSColor(hex: slice.color)).gradient)
                .cornerRadius(3)
        }
        .chartYScale(domain: 0.0...60.0)
        .chartXAxis {
            AxisMarks { value in
                AxisValueLabel {
                    if let h = value.as(String.self), let n = Int(h), n % 2 == 0 { Text(h).monospacedDigit() }
                }
            }
        }
        .chartYAxis {
            AxisMarks(values: [0.0, 30.0, 60.0]) { value in
                AxisGridLine(stroke: StrokeStyle(lineWidth: 0.5, dash: [2, 3]))
                AxisValueLabel { if let m = value.as(Double.self) { Text("\(Int(m)) min") } }
            }
        }
        .chartLegend(.hidden)
        .frame(height: 170)
    }
}

// MARK: - Meistbenutzt

struct TopApps: View {
    let usage: [AppUsage]
    private let maxRows = 6

    var body: some View {
        let total = max(1, usage.reduce(Int64(0)) { $0 + $1.ms })
        let longest = max(1, usage.first?.ms ?? 1)
        VStack(spacing: 10) {
            ForEach(usage.prefix(maxRows)) { app in
                HStack(spacing: 12) {
                    AppIcon(name: app.name, path: app.path, color: app.color)
                        .frame(width: 30, height: 30)
                    VStack(alignment: .leading, spacing: 5) {
                        HStack {
                            Text(displayName(app.name))
                                .font(.callout.weight(.medium))
                                .lineLimit(1)
                            Spacer()
                            Text(TimelineStore.durationText(ms: app.ms))
                                .font(.callout)
                                .monospacedDigit()
                                .foregroundStyle(.secondary)
                        }
                        GeometryReader { geo in
                            Capsule()
                                .fill(Color(nsColor: NSColor(hex: app.color)).gradient)
                                .frame(width: max(6, geo.size.width * CGFloat(app.ms) / CGFloat(longest)))
                        }
                        .frame(height: 6)
                    }
                    Text("\(Int((Double(app.ms) / Double(total) * 100).rounded())) %")
                        .font(.caption.weight(.semibold))
                        .monospacedDigit()
                        .foregroundStyle(.secondary)
                        .frame(width: 38, alignment: .trailing)
                }
            }
        }
    }
}

/// Echtes App-Symbol (aus dem .app-Paket); ohne Pfad ein Monogramm in der App-Farbe.
struct AppIcon: View {
    let name: String
    let path: String?
    let color: String

    var body: some View {
        if let image = AppIcon.icon(for: path) {
            Image(nsImage: image)
                .resizable()
                .interpolation(.high)
                .aspectRatio(contentMode: .fit)
                .shadow(color: .black.opacity(0.25), radius: 2, y: 1)
        } else {
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .fill(Color(nsColor: NSColor(hex: color)).gradient)
                .overlay {
                    Text(String(displayName(name).prefix(1)).uppercased())
                        .font(.system(size: 15, weight: .bold, design: .rounded))
                        .foregroundStyle(.white)
                }
                .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(.white.opacity(0.25)))
                .shadow(color: .black.opacity(0.25), radius: 2, y: 1)
        }
    }

    @MainActor private static var cache: [String: NSImage] = [:]

    @MainActor static func icon(for path: String?) -> NSImage? {
        guard let path, path.hasSuffix(".app"), FileManager.default.fileExists(atPath: path) else { return nil }
        if let hit = cache[path] { return hit }
        let image = NSWorkspace.shared.icon(forFile: path)
        cache[path] = image
        return image
    }
}
