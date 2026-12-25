// Run after `cap add android` (npm run setup does it). Safe to run again.
//  1. network security config: trust user-installed CAs (your mkcert CA) and allow plain http on the LAN
//  2. AndroidManifest: reference that config, and open muninn://pair?... links in this app
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const main = path.join(root, "android", "app", "src", "main");
const manifestPath = path.join(main, "AndroidManifest.xml");
if (!fs.existsSync(manifestPath)) {
  console.error("android/ not found. Run `npx cap add android` first.");
  process.exit(1);
}

const xmlDir = path.join(main, "res", "xml");
fs.mkdirSync(xmlDir, { recursive: true });
fs.writeFileSync(path.join(xmlDir, "network_security_config.xml"), `<?xml version="1.0" encoding="utf-8"?>
<network-security-config>
    <!-- Huginn runs on your own PC: it may use plain http, or https with a CA you installed on the phone. -->
    <base-config cleartextTrafficPermitted="true">
        <trust-anchors>
            <certificates src="system" />
            <certificates src="user" />
        </trust-anchors>
    </base-config>
</network-security-config>
`);

let xml = fs.readFileSync(manifestPath, "utf8");
const changes = [];

if (!xml.includes("android:networkSecurityConfig")) {
  xml = xml.replace("<application", '<application\n        android:networkSecurityConfig="@xml/network_security_config"');
  changes.push("networkSecurityConfig");
}
if (!xml.includes("android:usesCleartextTraffic")) {
  xml = xml.replace("<application", '<application\n        android:usesCleartextTraffic="true"');
  changes.push("usesCleartextTraffic");
}
if (!xml.includes('android:scheme="muninn"')) {
  const filter = `
            <intent-filter>
                <action android:name="android.intent.action.VIEW" />
                <category android:name="android.intent.category.DEFAULT" />
                <category android:name="android.intent.category.BROWSABLE" />
                <data android:scheme="muninn" android:host="pair" />
            </intent-filter>
        `;
  if (!xml.includes("</activity>")) {
    console.error("Could not find the MainActivity in AndroidManifest.xml; add the muninn:// intent-filter by hand (see mobile/README.md).");
    process.exit(1);
  }
  xml = xml.replace("</activity>", `${filter}</activity>`);
  changes.push("muninn:// intent-filter");
}

fs.writeFileSync(manifestPath, xml);
console.log(changes.length ? `Patched AndroidManifest.xml: ${changes.join(", ")}` : "AndroidManifest.xml already patched.");
console.log("Wrote res/xml/network_security_config.xml");
