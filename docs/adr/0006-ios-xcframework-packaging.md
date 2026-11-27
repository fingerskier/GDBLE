# ADR 0006: iOS xcframework packaging and Bluetooth usage-description injection

- Status: Accepted
- Date: 2026-11-27
- Extends: ADR 0003

## Context

Godot's iOS exporter links GDExtension frameworks into the generated Xcode project, and iOS terminates an app the first time it uses CoreBluetooth without `NSBluetoothAlwaysUsageDescription` in its `Info.plist`. Users should not have to write that key by hand, and the packaging must fit the existing release provenance checks.

## Decision

Ship iOS as `addons/gdble/libgdble.ios.xcframework` with two slices, `ios-arm64` (device, `aarch64-apple-ios`) and `ios-arm64-simulator` (`aarch64-apple-ios-sim`). Each slice holds `libgdble.framework` containing the executable `libgdble` and an `Info.plist`. The manifest keys `ios.debug` and `ios.release` both point at the xcframework. The framework `CFBundleIdentifier` is `org.gdble.ios`, matching the `org.gdble.android` namespace, and the install name is `@rpath/libgdble.framework/libgdble`.

Minimum OS is set per slice. The device slice has `MinimumOSVersion=13.0` and binary `minos` 13.0. The simulator slice has `MinimumOSVersion=14.0` and `minos` 14.0, because rustc's `aarch64-apple-ios-sim` target floors at 14.0 and arm64 simulators exist only from iOS 14. Every iOS cargo invocation still sets `IPHONEOS_DEPLOYMENT_TARGET=13.0`, and `scripts/validate-ios-xcframework.py` checks that each plist value equals its binary's `minos`.

The usage description is injected by a Rust editor export plugin in `src/editor_export.rs`: `GdbleEditorPlugin` registers `GdbleExportPlugin`, and gdext registers both automatically. No GDScript fallback was needed; the Rust path was verified by exporting with Godot 4.2.2 and 4.7.2.

- The key is `NSBluetoothAlwaysUsageDescription`. The default string is `"This app uses Bluetooth to communicate with nearby devices."`; the project setting `gdble/ios/bluetooth_usage_description` overrides it.
- Godot calls `export_begin` for every export, so injection is gated on the export's `ios` feature tag. `supports_platform` does not provide this gate.
- On Godot 4.2 the plugin always injects, because 4.2 has no `application/additional_plist_content` preset option to inspect. On 4.3 and later it skips injection only when that option already has a top-level `<key>NSBluetoothAlwaysUsageDescription</key>`, so a preset-supplied string wins. Godot inserts the option into the top-level dictionary of the app's `Info.plist`, and plist keys are exact: a key with surrounding whitespace, a key in a nested `<dict>` or `<array>`, and a commented-out key are not that key, so the plugin still injects for them. A small scanner in `src/editor_export.rs` tracks element nesting and skips comments, CDATA sections and processing instructions; anything it cannot follow counts as no key.
- Godot 4.5 and later expose `add_apple_embedded_platform_plist_content`, which the plugin calls dynamically when present. Otherwise it calls `add_ios_plist_content`, which is deprecated but still present in 4.7.
- macOS exports receive nothing. The plugin's structure leaves room for that later.

Official Godot export templates ship an x86_64-only simulator `libgodot.a`, so an arm64-simulator app cannot link against them; a control build without GDBLE fails the same way. `scripts/test-ios-export.py --build` therefore verifies the device build only: `BUILD SUCCEEDED`, `libgdble.framework` embedded, and `otool -L` linkage. `--build-sim` is opt-in for custom templates that ship an arm64-simulator `libgodot`.

Godot 4.2.2 has no preset option for the minimum iOS version and hard-codes a deployment target of 12.0, below libgdble's 13.0; the linker only warns ("building for iOS-12.0"). Newer Godot versions expose `application/min_ios_version`, verified on 4.7.2. The documentation tells users to set the deployment target to 13.0 or higher: in the exported Xcode project on 4.2, and through that preset option on newer versions.

GDBLE does not add the `bluetooth-central` `UIBackgroundModes` entry, so iOS suspends BLE work while the app is in the background. Device IDs are CoreBluetooth identifiers with no guaranteed lifetime; applications should rescan instead of persisting them.

## Consequences

- Provenance is per file: `NATIVE` lists both slice binaries and `REQUIRED` lists the three plists (the bundle `Info.plist` and one per slice), so a missing or stale slice fails release validation.
- Building and smoke-testing iOS needs a macOS runner (`xcodebuild`, `otool`, the iOS SDK). Release builds depend on the `ios` build job and the two `ios-export` smoke jobs (Godot 4.2.2 and 4.7.2).
- The simulator slice is validated for structure only. Linking an arm64-simulator app needs custom templates.
- Known test gap: the macOS export case that expects zero occurrences of the key cannot detect a regression of the feature-tag gate, because the macOS exporter never reads iOS plist content. The gate is covered only by the iOS cases and by review.
- The 4.2-only unconditional injection means a user on 4.2 cannot supply the key through the preset; they override the string with the project setting instead.
