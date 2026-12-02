/* ---------- server calls ---------- */
class ApiError extends Error { constructor(code, message) { super(message); this.code = code; } }
async function api(path, body = {}) {
  let res;
  try {
    res = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json", "X-HOI4-Checker": "1" }, body: JSON.stringify(body) });
  } catch (e) {
    throw new ApiError("offline", "The app is not running any more. Close this window and start it again.");
  }
  let data = {};
  try { data = await res.json(); } catch (e) { /* ignore */ }
  if (!res.ok) throw new ApiError(data.error || "http", data.message || `Request failed (${res.status})`);
  return data;
}

