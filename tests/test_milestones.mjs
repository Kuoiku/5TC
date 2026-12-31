import assert from "node:assert/strict";
import { backoffSeconds, configuredWebhookUrl, milestonePayload, MILESTONES, notifyMilestones } from "../lib/milestones.mjs";

assert.equal(configuredWebhookUrl(""), "");
assert.equal(configuredWebhookUrl("http://example.invalid/hook"), "");
assert.equal(configuredWebhookUrl("not a url"), "");
assert.equal(configuredWebhookUrl("https://example.invalid/hook"), "https://example.invalid/hook");

assert.deepEqual(MILESTONES, [500, 1000, 2000]);
assert.equal(backoffSeconds(0), 60);
assert.equal(backoffSeconds(1), 120);
assert.equal(backoffSeconds(2), 240);
assert.equal(backoffSeconds(10), 3600);

const payload = milestonePayload({
  resolved: 500,
  hitRate: 0.54,
  brier: 0.24,
  calibration: [{ bucket: "50-60%", n: 10, meanPredicted: 0.55, observedUp: 0.5 }],
  paperPnlPerShare: -0.02,
  firstWindowAt: "2026-12-31T03:05:00.000Z",
  lastWindowAt: "2026-12-31T08:00:00.000Z",
}, 500);

assert.deepEqual(Object.keys(payload), [
  "milestone", "resolved", "hit_rate", "brier", "calibration", "pnl_after_fees", "first_window", "last_window", "app",
]);
assert.equal(payload.milestone, 500);
assert.equal(payload.app, "btc-five-desk");
assert.equal(payload.hit_rate, 0.54);
assert.equal(payload.pnl_after_fees, -0.02);

const oldUrl = process.env.MILESTONE_WEBHOOK_URL;
const oldSecret = process.env.MILESTONE_WEBHOOK_SECRET;
delete process.env.MILESTONE_WEBHOOK_URL;
process.env.MILESTONE_WEBHOOK_SECRET = "test-secret-not-for-network";
let posted = false;
try {
  const skipped = await notifyMilestones({ resolved: 2000 }, async () => {
    posted = true;
    throw new Error("no se debe enviar un aviso de prueba");
  });
  assert.equal(skipped.skipped, true);
  assert.equal(posted, false);
  process.env.MILESTONE_WEBHOOK_URL = "http://example.invalid/hook";
  const skippedHttp = await notifyMilestones({ resolved: 2000 }, async () => {
    posted = true;
    throw new Error("no se debe enviar un aviso de prueba");
  });
  assert.equal(skippedHttp.skipped, true);
  assert.equal(posted, false);
} finally {
  if (oldUrl === undefined) delete process.env.MILESTONE_WEBHOOK_URL;
  else process.env.MILESTONE_WEBHOOK_URL = oldUrl;
  if (oldSecret === undefined) delete process.env.MILESTONE_WEBHOOK_SECRET;
  else process.env.MILESTONE_WEBHOOK_SECRET = oldSecret;
}
console.log("test_milestones.mjs: assertions passed");
