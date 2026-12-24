// swift-tools-version: 6.0
// JARVIS's native services: ears (Parakeet), voice (Kokoro) and brain (Apple's on-device model).
// Built by core/native.py or tools/build_native.sh; the binary lands in .build/release/jarvis-native.
import PackageDescription

let package = Package(
    name: "jarvis-native",
    platforms: [.macOS(.v15)],
    dependencies: [
        // Apache-2.0. Pinned: the Core ML assets are fetched by this exact version.
        .package(url: "https://github.com/FluidInference/FluidAudio", exact: "0.18.7")
    ],
    targets: [
        .executableTarget(
            name: "jarvis-native",
            dependencies: [.product(name: "FluidAudio", package: "FluidAudio")],
            path: "Sources/JarvisNative",
            swiftSettings: [.swiftLanguageMode(.v5)]
        )
    ]
)
