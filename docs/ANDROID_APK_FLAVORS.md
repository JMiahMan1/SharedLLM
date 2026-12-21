# Android APK Flavors

The Jarvis Android app (`services/ui/android/`) supports product flavors so the
same codebase can produce standalone APKs for different app entry points.

## Flavors

Defined in `services/ui/android/app/build.gradle` (`flavorDimensions "app"`):

| Flavor | Application ID | App name | Default start route |
|---|---|---|---|
| `full` | `com.jarvisos.app` | Jarvis OS | *(none; normal launch)* |
| `beloved` | `com.jarvisos.app.beloved` | Jarvis Beloved | `/beloved` |
| `family` | `com.jarvisos.app.family` | Jarvis Family | `/family` |
| `kiosk` | `com.jarvisos.app.kiosk` | Jarvis Kiosk | *(none; normal launch)* |

All flavors share the same libraries and web assets. Flavor-specific Android
resources live under `services/ui/android/app/src/<flavor>/res/` (for example
`values/strings.xml` for name/route, and `mipmap-*` for launcher icon overrides).

## Build

One-command / parameterized script:

```bash
scripts/build_android_apk.sh --flavor full --type release
scripts/build_android_apk.sh --flavor beloved --type debug
scripts/build_android_apk.sh --flavor family --type release
```

Direct Gradle tasks also work (from `services/ui/android/`):

```bash
./gradlew assembleFullRelease
./gradlew assembleBelovedDebug
./gradlew testFullDebugUnitTest
./gradlew lintFullDebug
```

## Update metadata

`/api/app-updates/version` accepts `?flavor=<name>` and returns the APK metadata
for that flavor (`apk_url`, `apk_version_code`, `apk_sha256`, `apk_flavor`).
The default flavor is `full`, which keeps existing clients compatible.

The publish endpoint (`POST /api/app-updates/publish`) accepts a `flavor` form
field and stores per-flavor APKs/metadata (`jarvis-os-<flavor>.apk`) without
overwriting the default full APK metadata.

## Data isolation

Each flavor uses a distinct Android `applicationId`, so Android installs and
local app sandboxes are isolated per flavor. Backend chat data stores remain
separated by server-side chat type/permissions (for example private chat /
Beloved vs. other chat surfaces); flavor packaging does not merge or bypass
those stores.

## Companion app handoff

When running the main `full` Android app (`com.jarvisos.app`), navigating to
`/beloved` or `/family` checks whether the corresponding complimentary split APK
(`com.jarvisos.app.beloved` or `com.jarvisos.app.family`) is installed on the
device. If installed, `DeviceInfoPlugin.launchCompanionApp` opens the
complimentary APK directly (preserving the target route); otherwise, the main
app renders the section as usual.
