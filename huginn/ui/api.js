// Adapter to Huginn's local admin API. The custom header is what makes other websites unable to call it.
export class AdminApi {
  async #request(path, options = {}) {
    const headers = { "X-Huginn-Admin": "1", ...(options.body ? { "Content-Type": "application/json" } : {}) };
    const r = await fetch(path, { ...options, headers });
    const body = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(body.detail || r.statusText);
    return body;
  }
  overview() { return this.#request("/api/admin/overview"); }
  startPairing() { return this.#request("/api/admin/pairing", { method: "POST" }); }
  unpair(id) { return this.#request(`/api/admin/devices/${encodeURIComponent(id)}`, { method: "DELETE" }); }
}
