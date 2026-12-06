async function recordAuditEvent(action, actorId) {
  return { action, actorId, ts: Date.now() };
}
module.exports = { recordAuditEvent };
