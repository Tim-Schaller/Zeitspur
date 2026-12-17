import Charts
import SwiftUI

/// "Nach Programm": wie lange welches Programm an diesem Tag vorn war - die größten acht, der Rest zusammen.
struct UsageChart: View {
    let usage: [AppUsage]
    private let maxBars = 8

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Nach Programm")
                .font(.headline)
            Chart(bars) { item in
                BarMark(x: .value("Dauer", Double(item.ms) / 3_600_000), y: .value("Programm", item.name))
                    .foregroundStyle(Color(nsColor: NSColor(hex: item.color)))
                    .cornerRadius(5)
                    .annotation(position: .trailing, alignment: .leading, spacing: 6) {
                        Text(TimelineStore.durationText(ms: item.ms))
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .monospacedDigit()
                    }
            }
            .chartXAxis(.hidden)
            .chartYAxis {
                AxisMarks { _ in AxisValueLabel().font(.callout) }
            }
            .chartLegend(.hidden)
            .frame(height: CGFloat(bars.count) * 30)
        }
    }

    private var bars: [AppUsage] {
        guard usage.count > maxBars else { return usage }
        let rest = usage.dropFirst(maxBars - 1).reduce(Int64(0)) { $0 + $1.ms }
        return Array(usage.prefix(maxBars - 1)) + [AppUsage(name: "Weitere", ms: rest, color: "#8e8e93")]
    }
}
