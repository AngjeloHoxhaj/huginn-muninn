import assert from "node:assert/strict";
import test from "node:test";

import { normalizeServer, parsePairLink, serverCandidates } from "../../muninn/pairlink.js";

test("normalizeServer keeps only the origin and rejects non-http", () => {
  assert.equal(normalizeServer("https://192.168.1.5:8000/some/path#x"), "https://192.168.1.5:8000");
  assert.equal(normalizeServer("192.168.1.5:8000"), "");                       // no scheme and none given
  assert.equal(normalizeServer("192.168.1.5:8000", "http"), "http://192.168.1.5:8000");
  assert.equal(normalizeServer("ftp://pc"), "");
  assert.equal(normalizeServer("javascript:alert(1)"), "");
  assert.equal(normalizeServer(""), "");
});

test("serverCandidates tries https before http for a bare address", () => {
  assert.deepEqual(serverCandidates("pc.local:8000"), ["https://pc.local:8000", "http://pc.local:8000"]);
  assert.deepEqual(serverCandidates("http://10.0.0.2:8000/"), ["http://10.0.0.2:8000"]);
  assert.deepEqual(serverCandidates("   "), []);
});

test("parsePairLink understands the app link, the browser link and a bare code", () => {
  const app = "muninn://pair?s=" + encodeURIComponent("https://192.168.1.5:8000") + "&c=ABCDEFGHJK";
  assert.deepEqual(parsePairLink(app), { server: "https://192.168.1.5:8000", code: "ABCDEFGHJK" });
  assert.deepEqual(parsePairLink("http://192.168.1.5:8000/#pair=abcdefghjk"), { server: "http://192.168.1.5:8000", code: "ABCDEFGHJK" });
  assert.deepEqual(parsePairLink("ABCDE FGHJK"), { server: "", code: "ABCDEFGHJK" });
  assert.deepEqual(parsePairLink("  abcde-fghjk "), { server: "", code: "ABCDEFGHJK" });
});

test("parsePairLink rejects anything else", () => {
  for (const bad of ["", "hello world!", "muninn://pair?s=https%3A%2F%2Fpc&c=", "muninn://pair?c=<script>", "https://pc:8000/", "file:///etc/passwd", "12"]) {
    assert.equal(parsePairLink(bad), null, bad);
  }
  assert.equal(parsePairLink("muninn://pair?s=javascript%3Aalert(1)&c=ABCDEFGHJK").server, "");   // bad server is dropped, not trusted
});
