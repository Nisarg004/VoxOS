// swift-tools-version: 6.0
// One package for the whole Mac app (see report/ADR): each PRD "package" is a library target
// whose sources live at Packages/<Name>/Sources/<Name>.
import PackageDescription

let swiftSettings: [SwiftSetting] = [
    .swiftLanguageMode(.v6),
    .enableUpcomingFeature("ExistentialAny"),
]

func library(_ name: String, dependencies: [Target.Dependency] = []) -> Target {
    .target(
        name: name,
        dependencies: dependencies,
        path: "Packages/\(name)/Sources/\(name)",
        swiftSettings: swiftSettings
    )
}

func tests(_ name: String, dependencies: [Target.Dependency]) -> Target {
    .testTarget(
        name: "\(name)Tests",
        dependencies: dependencies,
        path: "Packages/\(name)/Tests/\(name)Tests",
        swiftSettings: swiftSettings
    )
}

let package = Package(
    name: "VoxOSMac",
    platforms: [.macOS(.v14)],
    products: [
        .executable(name: "VoxOS", targets: ["VoxOS"]),
        .library(name: "VoxCore", targets: ["VoxCore"]),
        .library(name: "VoxEar", targets: ["VoxEar"]),
        .library(name: "VoxEyes", targets: ["VoxEyes"]),
        .library(name: "VoxHands", targets: ["VoxHands"]),
        .library(name: "VoxGuard", targets: ["VoxGuard"]),
        .library(name: "VoxFace", targets: ["VoxFace"]),
    ],
    targets: [
        library("VoxCore"),
        library("VoxEar", dependencies: ["VoxCore"]),
        library("VoxEyes", dependencies: ["VoxCore"]),
        library("VoxHands", dependencies: ["VoxCore", "VoxEyes", "VoxGuard", "VoxEar"]),
        library("VoxGuard", dependencies: ["VoxCore"]),
        library("VoxFace", dependencies: ["VoxCore", "VoxGuard", "VoxEyes", "VoxHands"]),
        .executableTarget(
            name: "VoxOS",
            dependencies: ["VoxCore", "VoxGuard", "VoxFace", "VoxEyes", "VoxHands", "VoxEar"],
            path: "VoxOS",
            exclude: ["VoxOS.entitlements"],
            swiftSettings: swiftSettings
        ),
        tests("VoxCore", dependencies: ["VoxCore"]),
        tests("VoxGuard", dependencies: ["VoxGuard"]),
        tests("VoxEyes", dependencies: ["VoxEyes", "VoxCore"]),
        tests("VoxHands", dependencies: ["VoxHands", "VoxEyes", "VoxGuard", "VoxCore"]),
        tests("VoxEar", dependencies: ["VoxEar", "VoxCore"]),
    ]
)
