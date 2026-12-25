# Family Games apps: LG webOS, Android phones and Android TV

The family games can open on an LG TV as their own app, full screen and
without the browser's bars. Without the app the games open in the TV's web
browser, as before. The family games page shows for each TV which of the two
it is; "Games app" appears after a game was opened on the TV once with the
app installed.

The app id is `com.alpaca.familygames` (setting `WEBOS_GAMES_APP_ID`). Jarvis
hands it the page's address when it opens it (`contentTarget`).

## 1. Build the app

In the games repository:

```bash
python3 scripts/build_webos_app.py
# writes data/family-games.ipk
```

The setting `WEBOS_SERVER_ADDR` (or the first argument) is the address of the
games server as a TV anywhere can reach it, not an address of the home network.

## 2. Switch Developer Mode on at the TV

LG allows apps of one's own only in Developer Mode, and that needs a free LG
developer account.

1. On the TV open LG's app store, search for **Developer Mode** and install
   the app.
2. Open it, sign in with the LG developer account and press
   **Dev Mode Status**. The TV restarts.
3. Open the app again and press **Key Server**. Note the TV's address and the
   six-character passphrase the app shows. Capitals matter.

## 3. Install the app

On a computer in the same network with LG's webOS command line tools:

```bash
ares-setup-device
# choose "add": any name (here "tv"), the TV's address, port 9922, user "prisoner", no password
ares-novacom --device tv --getkey
# asks for the passphrase
ares-install --device tv data/family-games.ipk
```

Then open a game on the TV from the family games page. The first time, the TV
asks whether Jarvis may connect: choose **Allow**.

## 4. Renew it before the time runs out

Developer Mode ends after a limited time. The Developer Mode app shows what is
left as **Remain Session**; **EXTEND** starts it again, as long as it has not
run out. When it runs out, LG removes the games app. The games then open in the
browser again; to get the app back, repeat steps 2 and 3.

## 5. The Android app (phones, tablets and Android TV)

`services/family-games-app` is a small app around the same pages: the touch page
with all games on a phone or tablet, the list for the remote on an Android TV.
It adds the share sheet for invitations, a screen that stays on during a game,
the whole screen, the remote's Back key and its own page when there is no
connection. The games live on the server, so a new version of a game needs no
new app.

- **Build:** the workflow *Family Games App* builds, tests and signs it, and
  publishes it beside the Jarvis app as `jarvis-os-games.apk`. The repository
  variable `FAMILY_GAMES_URL` holds the address of the games.
- **Phone or tablet:** open the games page in the phone's browser and tap **Get
  the Android app** (shown when the games server knows the address of the file,
  `FAMILY_GAMES_APK_URL`). Android asks once whether the browser may install apps.
- **Android TV:** install the same file with a file manager or with `adb install`.
- **Invitations open in the app** when the games server knows the public
  fingerprint of the signing key (`FAMILY_GAMES_APP_CERT`); otherwise they open
  in the browser.
