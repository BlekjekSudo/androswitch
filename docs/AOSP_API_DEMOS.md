# AOSP API Demos on HorizonOS

AndroSwitch runs APKs inside a HorizonOS homebrew process. The RustyDroid
interpreter executes DEX, the framework provides Android API behavior, and
the Horizon backend loads supported ARM64 libraries for direct execution.
libnx and the graphics/audio adapters connect the app to the console. This
flow requires neither an Android installation nor a guest Android kernel.
See the [architecture](ARCHITECTURE.md) and
[Horizon std evidence](HORIZON_STD_MIGRATION.md).

## Upstream review, 30 November 2026

The shipping source remains pinned to RustyDroid `33e7645`. The review fetched
[`02ff8a3`](https://github.com/nadabgfccvd/RustyDroid/commit/02ff8a395c3b2959b40a67a1a0f74e2aa8a64633),
dated 29 November 2026. The range has 231 commits and 360 changed paths.
A dry merge with AndroSwitch `2cd6ac2` reported 37 conflicted paths,
including the shared interpreter, heap/GC, framework dispatcher, APK resource
reader and dependency manifests.

| Area | What the update brings | Horizon integration |
| --- | --- | --- |
| DEX, dispatch and heap | Parser corrections, decoded-code sharing, invoke caches and compact values | Retest memory admission and existing JNI/GC ownership with the parser and VM changes together |
| Java and Android framework | Collator/CollationKey, reflection, resources, layout weights, dialogs, menus, drawables and Room/SQLite work | Route inherited methods through the real framework state, VFS and native SQLite backend |
| Graphics and native | Snapshot text shaping, bidi, and NDK library/ABI work | Reuse applicable algorithms and tests through the Horizon display/Mesa and ARM64 ABI adapters |
| Package formats and host tooling | XAPK/split DEX support, Linux tooling and API inventory CSVs | Keep single-APK release scope, assess splits separately, and use the CSVs to seed the dispatch and behavior audit |

Keep the [upstream parity requirement](UPSTREAM_PARITY_PLAN.md) and the API 26
reference for AndroSwitch. Import and qualify upstream work in an isolated
integration checkout. The upstream CSVs identify API surface and descriptor
presence. Executed tests establish callable behavior on each backend.

## Build the fixture

The [source lock](../fixtures/m9/aosp-api-demos.lock.json) pins the AOSP
`android-8.0.0_r1` sample, Oreo SDK and Support v4 dependencies, and the
MMS compile-time sources used by the original build. The build retains the
original Java, AIDL, resources, assets and manifest. It links the sample
locally and signs it with a new fixture key. The signed APK hash therefore
identifies one build. Keep the same APK for comparisons across backends.
APK, downloaded files and signing key stay in ignored local storage.

With Python 3.12+, a JDK on PATH and Android SDK Build-Tools 35.0.0:

```powershell
python -X utf8 scripts/build-aosp-api-demos.py
```

The script prints the APK path under `local-artifacts/m9/aosp-api-demos/`.
An adjacent build receipt records hashes and signature verification. To
reproduce the startup check, point the existing harness at that APK and an
explicitly identified NRO and isolated Ryujinx profile:

```powershell
./scripts/test-ryujinx-external.ps1 -ApkPaths $apk -Nro $nro -Ryujinx $ryujinx `
    -RyujinxProfile $profile -Headless -StartupWaitMilliseconds 10000 `
    -TimeoutSeconds 240 -AllowDesktopEmulator
```

## Evidence and scenarios

The [startup report](../reports/aosp-api-demos-20261130.json) records two
launch attempts on the existing `5d12467` NRO in pinned diagnostic Ryujinx.
Both install successfully, fail in the original Activity's class initializer
at `java.text.Collator.getInstance()`, return to the launcher and restore the
test SD. Neither attempt produces a demo frame. The Android API 26 reference
image did not boot to ADB in the allotted time, with WHPX or with acceleration
disabled. The sample has no Android reference or physical Switch result yet.

RustyDroid added an implementation of `Collator` and `CollationKey` in
[`e4d038a`](https://github.com/nadabgfccvd/RustyDroid/commit/e4d038a3e3327af092dcabe78867755795f434c4).
It models a restricted collation repertoire and needs routing and tests in the
shipping VM. The original launcher then depends on `ListActivity` and
`PackageManager.queryIntentActivities` to enumerate and sort demos.
At `02ff8a3`, the latter returns an empty list in the RustyDroid reference
dispatcher and `ListActivity` has no implementation found in its VM source.
These are source findings, with actual execution still pending after Collator.

| Scenario | Acceptance | Current Ryujinx |
| --- | --- | --- |
| Install APK | Package/revision match the input and the original Activity is selected for launch | PASS |
| Demo menu and navigation | Nonempty, sorted demo groups. Open a child Activity, go Back, and return to the launcher | BLOCKED at class initialization |
| Views and themes | Open Controls, change a widget and see the corresponding redraw | NOT RUN |
| Activity and persistence | Compare lifecycle and intent behavior with Android. Change a preference and verify it after restart | NOT RUN |
| Graphics and input | AlphaBitmap, Touch Paint and OpenGL ES 2.0 produce the expected visible output and respond to their supported inputs | NOT RUN |
| Media | Play a local sample and verify output and cleanup | NOT RUN |

Record one result per scenario and backend. Verify the same APK first on
Android API 26 with a fixed locale. On Horizon verify input, visible content,
state changes, cleanup and a clean relaunch. Keep telephony, NFC, untested
sensors and other unavailable services outside the initial offline scenarios.

API Demos exercises flows from an independent app. Keep
[AndroSwitch Conformance](CONFORMANCE_SUITE.md) for assertions covering
JNI, native ABI, Vulkan, storage failures and console-specific services.
Keep [Mekorama and Candy Crush](M9_EXTERNAL_APPS.md) as separate first-screen
checks. None of these individual fixtures establishes full Android API coverage.
