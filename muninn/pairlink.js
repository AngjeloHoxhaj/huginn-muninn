// Pure helpers for server addresses and pairing links (unit-tested in tests/js/pairlink.test.mjs).
const CODE_RE = /^[A-Za-z0-9]{6,16}$/;

/** "https://192.168.1.5:8000/anything" -> "https://192.168.1.5:8000". Returns "" if it is not an http(s) address. */
export function normalizeServer(input, scheme = "") {
  let s = String(input || "").trim();
  if (!s) return "";
  if (!/^[a-z][a-z0-9+.-]*:\/\//i.test(s)) {
    if (!scheme) return "";
    s = `${scheme}://${s}`;
  }
  try {
    const u = new URL(s);
    return u.protocol === "http:" || u.protocol === "https:" ? u.origin : "";
  } catch { return ""; }
}

/** What to try for something typed by hand: an explicit scheme as is, otherwise https first, then http. */
export function serverCandidates(input) {
  const s = String(input || "").trim();
  if (!s) return [];
  if (/^https?:\/\//i.test(s)) { const n = normalizeServer(s); return n ? [n] : []; }
  return ["https", "http"].map((sch) => normalizeServer(s, sch)).filter(Boolean);
}

/**
 * Understands what a person can scan or paste:
 *   muninn://pair?s=<server url>&c=<code>      (Android app link from the dashboard)
 *   https://host:8000/#pair=<code>             (browser link)
 *   ABCDE FGHIJ                                (just the code)
 * Returns {server, code} (server may be "") or null.
 */
export function parsePairLink(text) {
  const s = String(text || "").trim();
  if (!s) return null;
  if (!s.includes("://")) {
    const compact = s.replace(/[\s-]/g, "");
    return CODE_RE.test(compact) ? { server: "", code: compact.toUpperCase() } : null;
  }
  try {
    const u = new URL(s);
    if (u.protocol === "muninn:") {
      const code = (u.searchParams.get("c") || "").trim();
      return CODE_RE.test(code) ? { server: normalizeServer(u.searchParams.get("s")), code: code.toUpperCase() } : null;
    }
    if (u.protocol === "http:" || u.protocol === "https:") {
      const m = u.hash.match(/pair=([A-Za-z0-9-]+)/);
      return m ? { server: u.origin, code: m[1].replace(/-/g, "").toUpperCase() } : null;
    }
  } catch { /* not a URL */ }
  return null;
}
