# Build scripts

`addons/gdble` is the canonical distribution directory.

- `build.ps1` / `build.sh`: build the current desktop host, optionally build Android, then generate `demo/addons/gdble`.
- `scripts/build-android.ps1` / `.sh`: build ARM64 and x86_64 Rust libraries, the GDBLE Android v2 AAR, and the separate locked btleplug bridge AAR.
- `scripts/build-ios.sh [--out DIR]`: on macOS, build the `aarch64-apple-ios` and `aarch64-apple-ios-sim` release libraries with `IPHONEOS_DEPLOYMENT_TARGET=13.0`, package them as `libgdble.ios.xcframework` (default output `addons/gdble`), and run the validator. The simulator slice's minimum OS is 14.0 because rustc floors that target there. Requires Xcode, both Rust targets, and Python 3.11+ (the validator needs the standard-library TOML parser).
- `scripts/validate-ios-xcframework.py <path/to/libgdble.ios.xcframework>`: validate slice layout, each slice's xcframework metadata (`LibraryPath` `libgdble.framework`, `SupportedArchitectures` `[arm64]`, `SupportedPlatform` `ios`, and `SupportedPlatformVariant` `simulator` on the simulator slice only), the three `Info.plist` files, `CFBundleIdentifier` `org.gdble.ios`, the `@rpath/libgdble.framework/libgdble` install name, that each slice's `MinimumOSVersion` equals its binary's `minos`, and embedded build info. Requires macOS developer tools and Python 3.11+.
- `scripts/test-ios-export.py --godot PATH --addon DIR [--build] [--build-sim] [--preset-key] [--platform macos]`: export a generated project for iOS and count the top-level `NSBluetoothAlwaysUsageDescription` keys in the exported `Info.plist` (exactly once expected; zero for a macOS export). `--build` also builds the exported Xcode project for the device and checks the embedded `libgdble.framework` and its `otool -L` linkage. `--build-sim` is opt-in for custom templates that ship an arm64-simulator `libgodot`; the official templates' simulator library is x86_64-only.
- `scripts/sync-demo-addon.ps1` / `.sh`: replace the generated Demo addon with the canonical addon.
- `scripts/check-lifecycle.py`: check the asynchronous ownership rules and per-frame event budget using Python 3.
- `scripts/validate-android-aar.py [directory]`: validate native libraries, the extension asset, plugin metadata, and Java classes in both AARs using Python 3. The default directory is `addons/gdble/android`.
- `scripts/release-notes.py <tag>`: require a matching Cargo version and a nonempty UTF-8 file at `release-notes/<tag>.md`. Requires Python 3.11+ for the standard-library TOML parser.
- `scripts/test-build-failures.ps1`: inject desktop Cargo, metadata, Android Rust, bridge Gradle, and plugin Gradle failures in isolated fixtures under `target/`. Verify failure propagation, working-directory restoration, and preservation of existing distribution artifacts.
- `python -m unittest discover -s scripts -p 'test_*.py'`: validate release notes, provenance, final-artifact testing, and real Git archive contents. Distribution checks require the root and addon license copies to agree.

All Cargo commands use `--locked`. Android builds require `cargo-ndk`, JDK 17, SDK 34, and `ANDROID_NDK_HOME`.

Desktop and Android scripts use `target/desktop-build` and `target/android-build`. Tests use independent directories (`target/repair-build`, `target/godot-source-build`, `target/godot-harness-build`); never share a Cargo target directory with copied review fixtures. The optional `test-harness` feature is exclusively for integration tests and must not be used to build release artifacts.

`scripts/artifact_provenance.py generate|validate` records/checks embedded build information, matching `LICENSE` copies, and the complete addon hash inventory. `scripts/test-godot.py --mode artifact` validates the actual packaged library without compiling; `--mode source`, `--mode harness`, and `--mode permissions` cover fresh source, callback success paths, and permission transitions. Harness checks also cover cancellation before old scan events drain, deferred request correlation, and String reason payloads. Pass `--godot /absolute/path/to/godot` when it is not on PATH.

PowerShell scripts check each native build command's exit code before copying its output. Both Android scripts resolve Cargo metadata from the repository root, so callers may start them from another directory.

Desktop output names:

- `libgdble.windows.x86_64.dll`
- `libgdble.linux.x86_64.so`
- `libgdble.macos.x86_64.dylib`
- `libgdble.macos.arm64.dylib`

iOS is released only as `libgdble.ios.xcframework` (slices `ios-arm64` and `ios-arm64-simulator`, each holding `libgdble.framework`).

Android is released only as:

- `android/gdble-release.aar`
- `android/btleplug-release.aar`

Raw Android `.so` files are generated inside the GDBLE AAR build directory and are not release files.

For a fresh Demo checkout, build and sync the addon first, then run the smoke test:

```bash
godot --headless --path demo --script smoke_test.gd
```

The test explicitly loads the `.gdextension` and resolves its classes through `ClassDB`, so it does not depend on an editor-generated `.godot/extension_list.cfg`. It exits with an error if loading fails or the checks do not finish within 10 seconds. Keep the generated `.godot` directory out of version control. CI runs the test on Godot 4.2.2 and 4.6.1.
