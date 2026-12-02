/* ---------- game version text ---------- */
/* Game version compatibility */
function versionText(m) {
  const game = state.check && state.check.game ? state.check.game.version : null;
  if (!m.supportedVersion) return "This mod doesn't say which game version it is made for.";
  if (!game) return `Made for game version ${m.supportedVersion}. Your game version couldn't be found, so it can't be compared.`;
  if (m.compat === "match") return `Made for game version ${m.supportedVersion}, which matches your game (${game}).`;
  if (m.compat === "older" && samePatchLine(m.supportedVersion, game)) return `Made for game version ${m.supportedVersion}; you have ${game}. Only the last number differs, so it usually still works, though the launcher may warn about it.`;
  if (m.compat === "older") return `Made for an older game version (${m.supportedVersion}); you have ${game}. It may not work properly until the mod is updated.`;
  if (m.compat === "newer") return `Made for a newer game version (${m.supportedVersion}); you have ${game}. Updating the game may be needed.`;
  return `Made for game version ${m.supportedVersion}.`;
}
// True when only the last number differs, e.g. 1.14.7 vs 1.14.8.
function samePatchLine(supported, game) {
  const a = (supported.match(/\d+/g) || []), b = (game.match(/\d+/g) || []);
  return a.length >= 3 && b.length >= 2 && a[0] === b[0] && a[1] === b[1];
}
function isVersionMismatch(m) { return m.compat === "older" || m.compat === "newer"; }

