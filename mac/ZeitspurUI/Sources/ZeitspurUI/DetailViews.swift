import MapKit
import SwiftUI

/// Inspector für einen Termin, ein Gespräch, eine Mail … (Ereignis eines Plugins).
struct EventDetail: View {
    let event: DayEvent
    let topInset: CGFloat

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                HStack(spacing: 10) {
                    RoundedRectangle(cornerRadius: 9, style: .continuous)
                        .fill(Color(nsColor: NSColor(hex: event.color)).gradient)
                        .frame(width: 34, height: 34)
                        .overlay(Image(systemName: symbol).foregroundStyle(.white).font(.system(size: 15, weight: .semibold)))
                    VStack(alignment: .leading, spacing: 2) {
                        Text(event.sourceLabel).font(.subheadline.weight(.semibold))
                        if let label = event.categoryLabel, !label.isEmpty {
                            Text([label, event.directionLabel ?? ""].filter { !$0.isEmpty }.joined(separator: " · "))
                                .font(.caption).foregroundStyle(.secondary)
                        }
                    }
                }
                Text(event.subject)
                    .font(.title3.weight(.semibold))
                    .textSelection(.enabled)
                Grid(alignment: .leading, horizontalSpacing: 12, verticalSpacing: 6) {
                    row("Zeit", "\(event.startLabel) – \(event.endLabel)")
                    row("Dauer", event.durationLabel)
                    if let location = event.location, !location.isEmpty { row("Ort", location) }
                    if let organizer = event.organizer, !organizer.isEmpty { row("Organisator", organizer) }
                }
                .font(.callout)
                if let attendees = event.attendees, !attendees.isEmpty {
                    VStack(alignment: .leading, spacing: 6) {
                        Text("Teilnehmer").font(.callout).foregroundStyle(.secondary)
                        Text(attendees.replacingOccurrences(of: "; ", with: "\n"))
                            .font(.callout)
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(12)
                            .background(.quaternary.opacity(0.5), in: RoundedRectangle(cornerRadius: 10))
                    }
                }
            }
            .padding(16)
            .padding(.top, topInset)
        }
        .ignoresSafeArea(.container, edges: .top)
    }

    private var symbol: String {
        switch event.category {
        case "call", "conversation": return "phone.fill"
        case "mail_sent", "mail_received": return "envelope.fill"
        case "notification": return "bell.fill"
        case "web": return "globe"
        case "commit", "github": return "chevron.left.forwardslash.chevron.right"
        case "pc_on": return "desktopcomputer"
        case "wifi": return "wifi"
        default: return "calendar"
        }
    }

    private func row(_ label: String, _ value: String) -> some View {
        GridRow {
            Text(label).foregroundStyle(.secondary)
            Text(value).textSelection(.enabled)
        }
    }
}

/// Inspector für einen Abschnitt der Standort-Spur: Aufenthalt (benennbar), Fahrt oder unbekannt.
struct PlaceDetail: View {
    @Bindable var store: TimelineStore
    let segment: LocationSegment
    @State private var newName = ""
    @State private var nameError: String?
    @State private var saving = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                if store.state?.mapEnabled == true, let coordinate {
                    Map(initialPosition: .region(MKCoordinateRegion(center: coordinate, latitudinalMeters: 900,
                                                                    longitudinalMeters: 900))) {
                        Marker(segment.label, systemImage: segment.kind == "trip" ? "car.fill" : "mappin",
                               coordinate: coordinate)
                            .tint(Color(nsColor: NSColor(hex: segment.colorHex)))
                        if let route {
                            MapPolyline(coordinates: route).stroke(.orange, lineWidth: 4)
                        }
                    }
                    .mapStyle(.standard(pointsOfInterest: .excludingAll))
                    .frame(height: 220)
                    .clipShape(RoundedRectangle(cornerRadius: 12))
                    .id(segment.tsStart)       // anderer Abschnitt: Karte neu ausrichten
                }
                Label(title, systemImage: symbol)
                    .font(.title3.weight(.semibold))
                    .textSelection(.enabled)
                Grid(alignment: .leading, horizontalSpacing: 12, verticalSpacing: 6) {
                    row("Zeit", segment.span)
                    row("Dauer", segment.durationLabel)
                    if let distance = segment.distanceLabel, !distance.isEmpty { row("Strecke", distance) }
                    if !segment.sources.isEmpty { row("Belege", segment.sources.joined(separator: ", ")) }
                    if let coords = segment.coordsLabel, segment.kind == "stay" { row("Koordinaten", coords) }
                    if let ssid = segment.ssid { row("WLAN", ssid) }
                }
                .font(.callout)
                if segment.fullyInferred {
                    Label(segment.kind == "trip" ? "Fahrt nicht aufgezeichnet – erschlossen aus den Orten davor und danach"
                                                 : "Ohne Messung – erschlossen aus den Belegen davor und danach",
                          systemImage: "questionmark.circle")
                        .font(.callout).foregroundStyle(.secondary)
                } else if !segment.inferredLabel.isEmpty {
                    Label("Davon \(segment.inferredLabel) ohne Messung (schraffiert)", systemImage: "questionmark.circle")
                        .font(.callout).foregroundStyle(.secondary)
                }
                if let addresses = segment.addresses, !addresses.isEmpty {
                    Text("Laut Dawarich: " + addresses.joined(separator: "; "))
                        .font(.callout).foregroundStyle(.secondary)
                }
                if segment.kind == "stay" && (segment.lat != nil || segment.ssid != nil) {
                    nameField
                }
            }
            .padding(16)
            .padding(.top, store.titlebarHeight)
        }
        .ignoresSafeArea(.container, edges: .top)
        .onAppear { newName = segment.name ?? "" }
        .onChange(of: segment) { newName = segment.name ?? ""; nameError = nil }
    }

    private var nameField: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(segment.name == nil ? "Ort benennen" : "Ort umbenennen").font(.headline)
            HStack {
                TextField("z. B. Büro", text: $newName)
                    .textFieldStyle(.roundedBorder)
                    .onSubmit(save)
                Button("Sichern", action: save)
                    .buttonStyle(.glassProminent)
                    .disabled(saving || newName.trimmingCharacters(in: .whitespaces).isEmpty || newName == segment.name)
            }
            if let nameError {
                Text(nameError).font(.callout).foregroundStyle(.red)
            } else {
                Text("Gilt sofort, auch für frühere Tage.").font(.caption).foregroundStyle(.secondary)
            }
        }
        .padding(14)
        .glassEffect(.regular, in: .rect(cornerRadius: 14))
    }

    private func save() {
        let name = newName.trimmingCharacters(in: .whitespaces)
        guard !name.isEmpty, name != segment.name else { return }
        saving = true
        Task {
            nameError = await store.namePlace(name, segment: segment)
            saving = false
        }
    }

    private var title: String {
        switch segment.kind {
        case "stay": return segment.label
        case "trip": return "\(segment.label)\(segment.route.map { " \($0)" } ?? "")"
        default: return "Ort unbekannt"
        }
    }

    private var symbol: String {
        switch segment.kind {
        case "stay": return "mappin.circle.fill"
        case "trip":
            return ["bike": "bicycle", "walk": "figure.walk", "train": "tram.fill", "flight": "airplane",
                    "boat": "ferry.fill"][segment.mode ?? ""] ?? "car.fill"
        default: return "questionmark.circle"
        }
    }

    private var coordinate: CLLocationCoordinate2D? {
        if let lat = segment.lat, let lon = segment.lon { return CLLocationCoordinate2D(latitude: lat, longitude: lon) }
        return route?.first
    }

    private var route: [CLLocationCoordinate2D]? {
        guard let path = segment.path, path.count > 1 else { return nil }
        return path.compactMap { $0.count >= 2 ? CLLocationCoordinate2D(latitude: $0[0], longitude: $0[1]) : nil }
    }

    private func row(_ label: String, _ value: String) -> some View {
        GridRow {
            Text(label).foregroundStyle(.secondary)
            Text(value).textSelection(.enabled)
        }
    }
}

/// "Orte" in der Tagesansicht: Tagesablauf (Aufenthalte und Fahrten) und - nur bei eingeschalteter Karte - eine
/// Apple-Karte mit allen Orten des Tages. Klick auf einen Eintrag zeigt ihn im Inspector.
struct PlacesCard: View {
    @Bindable var store: TimelineStore
    let segments: [LocationSegment]

    var body: some View {
        GlassCard(title: "Orte", systemImage: "mappin.and.ellipse") {
            HStack(alignment: .top, spacing: 16) {
                if store.state?.mapEnabled == true, !pins.isEmpty {
                    Map(initialPosition: .automatic) {
                        ForEach(pins, id: \.index) { pin in
                            Marker(pin.segment.label, systemImage: "mappin", coordinate: pin.coordinate)
                                .tint(Color(nsColor: NSColor(hex: pin.segment.colorHex)))
                        }
                        ForEach(routes, id: \.index) { route in
                            MapPolyline(coordinates: route.coordinates).stroke(.orange, lineWidth: 3)
                        }
                    }
                    .mapStyle(.standard(pointsOfInterest: .excludingAll))
                    .frame(minWidth: 260, maxWidth: .infinity, minHeight: 240)
                    .clipShape(RoundedRectangle(cornerRadius: 14))
                    .id(store.dayKey)
                }
                VStack(alignment: .leading, spacing: 2) {
                    ForEach(Array(segments.enumerated()), id: \.offset) { index, segment in
                        Button { store.pick(.place(index)) } label: { row(segment, selected: store.selectedPlace == index) }
                            .buttonStyle(.plain)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
    }

    private func row(_ segment: LocationSegment, selected: Bool) -> some View {
        HStack(spacing: 10) {
            Image(systemName: segment.kind == "trip" ? "arrow.triangle.turn.up.right.circle.fill"
                  : segment.kind == "stay" ? "mappin.circle.fill" : "questionmark.circle")
                .foregroundStyle(Color(nsColor: NSColor(hex: segment.colorHex)))
                .font(.title3)
            VStack(alignment: .leading, spacing: 1) {
                Text(segment.kind == "trip" ? "\(segment.label)\(segment.route.map { " \($0)" } ?? "")"
                     : segment.kind == "stay" ? segment.label : "Ort unbekannt")
                    .font(.callout.weight(.medium))
                    .lineLimit(1)
                Text("\(segment.span) · \(segment.durationLabel)")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .monospacedDigit()
            }
            Spacer()
        }
        .padding(.horizontal, 8).padding(.vertical, 5)
        .background(selected ? AnyShapeStyle(.tint.opacity(0.18)) : AnyShapeStyle(.clear), in: RoundedRectangle(cornerRadius: 8))
        .contentShape(Rectangle())
    }

    private struct Pin { let index: Int; let segment: LocationSegment; let coordinate: CLLocationCoordinate2D }
    private struct Route { let index: Int; let coordinates: [CLLocationCoordinate2D] }

    private var pins: [Pin] {
        segments.enumerated().compactMap { index, s in
            guard s.kind == "stay", let lat = s.lat, let lon = s.lon else { return nil }
            return Pin(index: index, segment: s, coordinate: CLLocationCoordinate2D(latitude: lat, longitude: lon))
        }
    }

    private var routes: [Route] {
        segments.enumerated().compactMap { index, s in
            guard s.kind == "trip", let path = s.path, path.count > 1 else { return nil }
            return Route(index: index, coordinates: path.compactMap {
                $0.count >= 2 ? CLLocationCoordinate2D(latitude: $0[0], longitude: $0[1]) : nil
            })
        }
    }
}
