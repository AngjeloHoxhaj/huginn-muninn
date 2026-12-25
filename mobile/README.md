# Muninn for Android (Capacitor)

The app is the `../muninn` web UI packed into an APK. It talks to Huginn over HTTP(S) exactly like the browser version;
the only difference is that the page comes from the APK (`https://localhost` inside the WebView) and every API call
goes to the PC address stored by the pairing screen (`muninn.server`).

## Build (once)
Needs Node.js, Android Studio (with an SDK) and a phone with USB debugging, or an emulator.
```bash
cd mobile
npm install
npm run setup        # cap add android + patch the manifest + copy ../muninn into the app
npm run open         # opens Android Studio: press Run
```
After every change in `../muninn`: `npm run sync`, then Run again (the UI lives inside the APK, so a new build is needed).
If `npm install` complains about versions, set all four `@capacitor/*` entries in package.json to the same current major.

## Connect to the PC
Open the app, go to **Home**, and either
* paste the **link** from the PC dashboard (*Pair a phone* -> "Muninn app" -> Copy) into *Pairing code or link*, or
* type the address (`https://192.168.1.5:8000`, or just `192.168.1.5:8000`) and the code.

Pointing the phone camera at the "Muninn app" QR code should offer to open the `muninn://` link in Muninn; some camera
apps do not open custom links, in which case use the copy/paste route.

## Certificates
* `https://`: install your mkcert `rootCA.pem` on the phone once (see the main README). The app trusts user-installed CAs.
* `http://`: works on the LAN without any certificate, but the token and your data cross the Wi-Fi unencrypted.

## Known limits of this first version
* Not built or run by the author of this scaffold: expect to fix small things in Android Studio and report them.
* Downloads from *Files* are handed to the phone's browser (a WebView has no download manager yet).
* No background work yet: the connection lives while the app is open. Notification sharing will add a native
  Kotlin plugin (`NotificationListenerService`) plus a foreground service.
* An APK carries its own copy of the UI, so keep the app and Huginn on the same version.
