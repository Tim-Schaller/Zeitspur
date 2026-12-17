// swift-tools-version: 6.0
// Native Mac-Oberfläche von Zeitspur (SwiftUI, Liquid Glass). Zeitspur lädt die Bibliothek in seinen eigenen
// Prozess (zeitspur/macnative.py) - Aufnahme, Datenbank und Plugins bleiben in Python.
import PackageDescription

let package = Package(
    name: "ZeitspurUI",
    platforms: [.macOS("26.0")],
    products: [.library(name: "ZeitspurUI", type: .dynamic, targets: ["ZeitspurUI"])],
    targets: [
        .target(name: "ZeitspurUI", path: "Sources/ZeitspurUI",
                swiftSettings: [.swiftLanguageMode(.v5)]),
    ]
)
