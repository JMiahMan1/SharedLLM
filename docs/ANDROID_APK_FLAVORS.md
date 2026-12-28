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
| `bible` | `com.jarvisos.app.bible` | Jarvis Bible | `/bible` |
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
scripts/build_android_apk.sh --flavor bible --type release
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
`/beloved`, `/family`, or `/bible` checks whether the corresponding complimentary split APK
(`com.jarvisos.app.beloved`, `com.jarvisos.app.family`, or `com.jarvisos.app.bible`) is installed on the
device. If installed, `DeviceInfoPlugin.launchCompanionApp` opens the
complimentary APK directly (preserving the target route); otherwise, the main
app renders the section as usual.

When the Bible companion APK is installed, the full app skips posting Bible
push notifications so the Bible icon's badge count reflects only Bible
notifications. The standalone Bible flavor posts only Bible notifications.

## Flavor registry (single source of truth)

`services/ui/android/flavors.json` is the registry for the `app` flavor
dimension. `services/ui/android/app/build.gradle` reads it at configuration
time to register `productFlavors` (dimension, applicationId suffix), so the
build, the build script, CI and the static contract tests in
`tests/unit/test_apk_flavor_registry.py` all validate the same file instead of
hardcoded duplicates.

To add a new Jarvis app flavor (for example Mail or Media/Books):

1. Add a `<slug>` entry to `flavors.json` with `applicationIdSuffix`,
   `displayName`, `route` and `launcherBackground` (leave `applicationIdSuffix`
   empty only for the `full` flavor).
2. Create `services/ui/android/app/src/<slug>/res/values/strings.xml` with
   `jarvis_app_flavor` (the slug), `jarvis_default_start_route` (empty for the
   default route, else an absolute in-app route such as `/family`), `app_name`
   (the `displayName`) and `title_activity_main`.
3. Optionally add
   `services/ui/android/app/src/<slug>/res/values/ic_launcher_background.xml`
   with the flavor's `launcherBackground` color to give the launcher icon its
   own background (the shared `ic_launcher_foreground` drawable and adaptive
   icon XML in `src/main/res/mipmap-anydpi-v26/` are reused).
4. Optionally add a manifest overlay at
   `services/ui/android/app/src/<slug>/AndroidManifest.xml` for a flavor-level
   manifest difference (see below).
5. Update the CI flavor `choice` list in `.github/workflows/android-build.yml`
   (the `scripts/build_android_apk.sh` script and Gradle tasks are already
   parameterized by slug, so no change is needed there).
6. Run `pytest tests/unit/test_apk_flavor_registry.py` and
   `pytest services/gateway/tests/test_apk_flavor_metadata.py`.

All flavors share the core UI/auth/E2EE libraries, the shared web bundle and
`src/main/AndroidManifest.xml`; only the package id, label, start route,
launcher icon and update metadata differ.

## Manifest template

`src/main/AndroidManifest.xml` is the shared manifest template. Flavors must
not duplicate its content: a flavor that needs a manifest-level difference (a
component, permission or metadata that exists only for that app) adds a thin
overlay at `src/<flavor>/AndroidManifest.xml`, which Gradle merges on top of
the template (flavor wins per element/attribute). Keep overlays minimal:
identity, launcher, deep-link and notification-channel differences live in
resources (`values/strings.xml`, `res/values/ic_launcher_background.xml`), so
the overlay is for when a flavor genuinely needs its own manifest entry.

## Isolation contract

- **applicationId**: each non-full flavor appends `.<slug>` to
  `com.jarvisos.app` (from `flavors.json`), so Android installs, local app
  sandboxes, launcher entries and notification channels are isolated per
  flavor. Notification channels are package-scoped on Android, so the distinct
  applicationId gives each flavor its own channel store; the shared
  `NotificationChannel` ids in SharedJava code therefore cannot collide with
  the full app or other flavors.
- **Launcher icons**: each flavor may override `ic_launcher_background` via its
  own `res/values/ic_launcher_background.xml`; `ic_launcher_foreground` and the
  adaptive-icon XML are shared.
- **Deep links**: links follow one shared in-app contract
  (`jarvis://open/<route>?focus=...`, handled by `DeepLink.java`). Each split
  APK is its own app, so a deep link opens that flavor's copy of it; the
  `custom_url_scheme` string records the app identity for that flavor.
- **Updates**: `/api/app-updates/version?flavor=<slug>` returns that flavor's
  APK metadata (`apk_url`, `apk_version_code`, `apk_sha256`, `apk_flavor`);
  `POST /api/app-updates/publish` accepts `flavor` and stores
  `jarvis-os-<slug>.apk` per flavor.
