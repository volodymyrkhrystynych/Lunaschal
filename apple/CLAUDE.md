# apple/CLAUDE.md

Working on the native iPhone/iPad/Watch client. What the client does and what is still outstanding is in [README.md](README.md), [SUPPORTED_FEATURES.md](SUPPORTED_FEATURES.md) and [docs/apple-offline-implementation.md](../docs/apple-offline-implementation.md); signing and release in [SIGNING.md](SIGNING.md). This file is about how to work on it.

**A Mac is available only occasionally.** Most development happens on Linux, where only `LunaschalCore` can be built and tested. So a Mac session is the chance to do whatever Linux cannot: anything in `App/` or `Watch/`, simulator UI tests, and installing on the real devices. Spend Mac time on those, and push logic down into `LunaschalCore` so the next change to it can be tested without a Mac.

## Mac setup

Most of this isn't preinstalled, and every missing piece fails with a message that doesn't name the fix:

- **Xcode 26.6** (matches CI's `DEVELOPER_DIR`). Simulator runtimes: iOS 26.5 **and watchOS 26.5**.
- **The watchOS runtime is required even for iPhone-only work.** The `Lunaschal` scheme embeds the Watch app, so `xcodebuild test` refuses to start without it: `watchOS 26.5 must be installed in order to test the scheme`. Install with `xcodebuild -downloadPlatform watchOS` (~4 GB).
- **XcodeGen**: `brew install xcodegen`. The `.xcodeproj` is generated and gitignored. Never edit it by hand; edit `project.yml`.
- **Python ≥ 3.10 for `tools/`.** macOS's `/usr/bin/python3` is 3.9, and `release.py` uses `zip(strict=True)`, so three release tests fail with `TypeError: zip() takes no keyword arguments`. That's the interpreter, not a bug. `brew install python@3.13` and run `python3.13` (Homebrew installs it versioned only).

## Commands

Run from the repo root:

```sh
swift test --package-path apple/LunaschalCore                     # core logic, also runs on Linux
python3.13 -m unittest discover -s apple/tools -p 'test_*.py'      # release/signing helpers

swift apple/tools/make_icons.swift                                 # once, before generating
xcodegen generate --spec apple/project.yml                         # after editing project.yml OR adding/removing a file

# iPhone: unit tests (AppTests) + UI tests (UITests). UI tests are slow, ~60 s for three.
xcodebuild -project apple/Lunaschal.xcodeproj -scheme Lunaschal \
  -destination 'platform=iOS Simulator,name=iPhone 17 Pro' \
  -parallel-testing-enabled NO -derivedDataPath apple/DerivedData CODE_SIGNING_ALLOWED=NO test

# iPad-only UI tests (CI's ipad job runs these, plus the notebook test)
#   add: -destination 'platform=iOS Simulator,name=iPad Pro 13-inch (M5)'
#        -only-testing:LunaschalUITests/OfflineCaptureTests/testDrawingWorkspaceReopensWithoutAServer
#        -only-testing:LunaschalUITests/OfflineCaptureTests/testLibraryCategoriesAndDownloadSettingsAreSeparate
#        -only-testing:LunaschalUITests/OfflineCaptureTests/testCompactIPadKeepsOneNavigationBar
#        -only-testing:LunaschalUITests/OfflineCaptureTests/testNewspaperScrollsAsOneColumn
#        -only-testing:LunaschalUITests/OfflineCaptureTests/testANewspaperPageTakesHalfPagesOfNotesBelowIt
#        -only-testing:LunaschalUITests/OfflineCaptureTests/testNotesPagesDoNotTurnWithASwipe
#        -only-testing:LunaschalUITests/OfflineCaptureTests/testDrawingToolbarStaysThroughPageChanges
#        -only-testing:LunaschalUITests/OfflineCaptureTests/testNotebookZoomIsOffUntilSwitchedOn
#        -only-testing:LunaschalUITests/OfflineCaptureTests/testNotebookInkLogShowsWhatHappened

xcodebuild -project apple/Lunaschal.xcodeproj -scheme LunaschalWatch \
  -sdk watchsimulator -destination 'generic/platform=watchOS Simulator' \
  -derivedDataPath apple/WatchDerivedData CODE_SIGNING_ALLOWED=NO build

# unsigned device archive + the same inspection CI does
xcodebuild -project apple/Lunaschal.xcodeproj -scheme Lunaschal -configuration Release \
  -destination 'generic/platform=iOS' -archivePath apple/Lunaschal.xcarchive CODE_SIGNING_ALLOWED=NO archive
python3.13 apple/tools/check_archive.py apple/Lunaschal.xcarchive
```

**XcodeGen collects sources by folder**, so a new `.swift` file in `App/`, `Watch/`, `AppTests/` or `UITests/` isn't compiled until you regenerate. A file that seems to be ignored usually just hasn't been picked up yet. `LunaschalCore` is an SPM package and picks up new files on its own.

The CI equivalent is `.github/workflows/apple.yml`. Match it rather than inventing new flags. It runs on pull requests and by hand, never on a push to `main`, as parallel jobs: Linux core and tool tests, the device archive with the Watch build, four shards of the iPhone UI tests, and the iPad tests. Four because GitHub runs at most five macOS jobs at once: with five shards plus the iPad job, the sixth simulator job waited for the first wave and a run took 40+ minutes. `tools/ui_shards.py` discovers tests by name and assigns the longest first to the lightest shard using `tools/ui_test_durations.json`; unknown tests get a 60-second estimate, and shard 1 reserves 60 seconds for the app unit tests and their launch. The workflow derives the shard count from its matrix. A failing simulator test gets one retry, and a test stuck for 5 minutes is stopped. The signed release (`apple-release.yml`) runs no tests; it builds whatever is at the tip of `main`.

The timing baseline comes from the iPhone jobs in [Apple app run 45999906647](https://github.com/volodymyrkhrystynych/Lunaschal/actions/runs/45999906647). Values are XCTest's reported seconds per UI test, taking the longest attempt when retried, excluding build and simulator startup. Refresh the JSON from later iPhone logs when the balance drifts; iPad durations differ and must not be mixed in. Entries for removed tests are harmless: discovery, never the timing file, determines what runs. These estimates balance normal execution, not unpredictable retry or runner delays — the iPhone job's `timeout-minutes` is what absorbs those, so raise it as the suite grows rather than letting one retry cancel a shard that was passing.

## Layout and where code belongs

- **`LunaschalCore/`** holds persistence, sync, request formats, retry/backoff, the SQLite replica, media verification and Watch handoff/receipts. CI also tests it in a `swift:6.2` **Linux** container, so it must compile without Apple frameworks. Linux-only and Apple-only imports are guarded with `#if canImport(...)` (see `JournalAPI.swift` for `FoundationNetworking`, `MediaStore.swift` for `CryptoKit`). SQLite comes in through the `CSQLite` system-library shim, not a package. Anything testable without UIKit/SwiftUI belongs here, with an XCTest beside it.
- **`App/`** is the SwiftUI app for iPhone and iPad (one target, `TARGETED_DEVICE_FAMILY 1,2`). Its Swift language mode is **5.0** (`SWIFT_VERSION` in `project.yml`), not 6.
- **`Share/`** is the share extension (`LunaschalShare`): a shared fic link goes to the server's import route. **`Shared/` is compiled into both the app and the extension** — the sign-in copy they share through the `group.com.lunaschal.mobile` App Group. Without signing (every simulator build here) there are no entitlements, so that copy is never made and the extension can only say "sign in first"; test its logic in `LunaschalCore` (`FicImport.swift`) instead.
- **`Widgets/`** is the Home Screen widget extension (`LunaschalWidgets`): Habits and To-Do, interactive through App Intents. It compiles `Shared/SharedSignIn.swift` alone, not the rest of `Shared/`. It talks to the app only through files in the `group.com.lunaschal.mobile` App Group — a snapshot and a queue of ticks — and every rule about them is in Core's `TodoWidget.swift` with its tests, because an unsigned simulator build has no App Group and its widgets can only say to open the app.
- **`Safari/`** is the Safari web extension (`LunaschalSafari`) that fills job applications. Its web files are the desktop `extension/`'s, copied in by a build script so there is one copy of the form code; only `Safari/Resources/manifest.json` and `background.js` are Safari's own. `SafariWebExtensionHandler.swift` makes each request with `Shared/SharedSignIn.swift`'s session, through Core's `ApplyBridge` (GET/POST under `/api/jobs/` only). An unsigned simulator build has no App Group, so there it always says to sign in; `check_archive.py` checks the copied files are in the bundle.
- **`Watch/`** is the watchOS app. **`App/Recorder.swift` is compiled into both targets**, so anything added to it must build for watchOS too: no UIKit, no iOS-only AVAudioSession options. The Watch scheme build catches this; the iPhone build doesn't.
- **`AppTests/`** holds unit tests that need the app module (PDFKit, PencilKit, drawing import). **`UITests/`** holds XCUITests. They run with no server: they test offline capture, drawing and library UI, and must never depend on reaching a backend. **Nothing resets the app between UI tests**: one simulator runs a whole shard, and the composer's draft, settings and saved captures carry from one test into the next (and from a failed attempt into its retry). A test that leaves something behind becomes another test's flake many tests later, so a test that saves from the composer or checks what it starts with calls `discardLeftoverDraft` first. When a UI test fails once and passes on retry, look at what an earlier test in its shard left behind before adding a wait.
- The server side is `backend/mobile_sync/` and `backend/tests/test_mobile_*.py`. A change to the sync protocol is a two-sided change, so run both pytest and `swift test`. The server's projections must never export credentials or stored filesystem paths.

## Things that must change together

- **Bundle identifiers** live in `project.yml` (every target, plus the Watch's `WKCompanionAppBundleIdentifier`), `tools/release.py`'s `BUNDLES` and `tools/check_archive.py`. **Use only the ones registered in the team, listed in [SIGNING.md](SIGNING.md)** (app, Watch, Watch complications, iPhone widgets, share sheet and Safari extension), and the same goes for App Groups: `group.com.lunaschal.mobile.watch` for the Watch side, `group.com.lunaschal.mobile` for the iPhone side. Never invent one for a new target: an unregistered ID cannot get a profile, and the release fails only after a whole archive has been built.
- **The background task id** lives in `project.yml`'s `BGTaskSchedulerPermittedIdentifiers` and `AppDelegate.syncIdentifier`.
- **Scope changes** go into README.md, SUPPORTED_FEATURES.md and the implementation tracker. Those documents make claims about what is and isn't verified, so keep "passed in simulator" and "verified on device" separate when updating them.

## Devices and signing

**Testing the simulator app against a real server needs an ad-hoc signature.** An unsigned build (`CODE_SIGNING_ALLOWED=NO`) has no keychain entitlement, so signing in fails with `-34018` and every later launch stops at "Could not open saved captures". The fixture-based UI tests never notice. For a live run, build with `CODE_SIGNING_ALLOWED=YES CODE_SIGN_IDENTITY=- CODE_SIGN_STYLE=Manual DEVELOPMENT_TEAM= PROVISIONING_PROFILE_SPECIFIER=` (no certificate, no team, no keychain identity). The app accepts only `https://` addresses, and a sign-in from `localhost` gets no token (`backend/auth.py` waves localhost through), so serve the scratch server (`test-env.sh`'s exports, `NETWORK_MODE=1`, `LUNASCHAL_PASSWORD`) on the Mac's LAN IP with a throwaway CA, which `xcrun simctl keychain <device> add-root-cert` trusts.

**Local signing isn't part of the workflow. Simulator testing is the bar on a Mac.** Build and test with `CODE_SIGNING_ALLOWED=NO`, as the commands above do. Don't set up certificates, profiles or Xcode accounts to get a device build. Builds reach the real devices through the GitHub `apple-release` workflow and TestFlight (see SIGNING.md). On device, the user checks what the simulator can't: microphone and lock-screen recording, Pencil, WatchConnectivity transfers, Tailscale/cellular switching. So when updating the docs, call a change "passed in simulator", not "verified on device".

**Team `4AG98Q33RQ` in `project.yml` is the user's. Never change it, and never point a build at whatever identities a Mac's keychain happens to hold.** A borrowed Mac may carry someone else's team, and signing against it would register Lunaschal's bundle ids there.
