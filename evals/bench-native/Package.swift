// swift-tools-version: 6.0
// VoxOS native test bench (PRD §10.1, docs/EVALS.md). Separate from apps/mac on purpose: the bench is a
// deterministic target app, not part of VoxOS.
import PackageDescription

let swiftSettings: [SwiftSetting] = [
    .swiftLanguageMode(.v6),
    .enableUpcomingFeature("ExistentialAny"),
]

let package = Package(
    name: "VoxBench",
    platforms: [.macOS(.v14)],
    products: [
        .executable(name: "VoxBench", targets: ["VoxBench"]),
        .library(name: "BenchCore", targets: ["BenchCore"]),
    ],
    targets: [
        .target(name: "BenchCore", swiftSettings: swiftSettings),
        .executableTarget(name: "VoxBench", dependencies: ["BenchCore"], swiftSettings: swiftSettings),
        .testTarget(name: "BenchCoreTests", dependencies: ["BenchCore"], swiftSettings: swiftSettings),
    ]
)
