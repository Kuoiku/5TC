import { sql } from "./db.mjs";

export const MILESTONES = [500, 1000, 2000];
let skipLogged = false;

export function backoffSeconds(attempts) {
  const n = Math.max(0, Number(attempts) || 0);
  return Math.min(3600, 60 * 2 ** n);
}

export function milestonePayload(stats, milestone) {
  return {
    milestone,
    resolved: stats.resolved,
    hit_rate: stats.hitRate,
    brier: stats.brier,
    calibration: stats.calibration,
    pnl_after_fees: stats.paperPnlPerShare,
    first_window: stats.firstWindowAt,
    last_window: stats.lastWindowAt,
    app: "btc-five-desk",
  };
}

export function configuredWebhookUrl(raw = process.env.MILESTONE_WEBHOOK_URL) {
  const value = String(raw || "").trim();
  if (!value) return "";
  let parsed;
  try {
    parsed = new URL(value);
  } catch {
    return "";
  }
  if (parsed.protocol !== "https:" || !parsed.hostname) return "";
  return parsed.toString();
}

function webhookUrl() {
  return configuredWebhookUrl();
}

function webhookSecret() {
  return (process.env.MILESTONE_WEBHOOK_SECRET || "").trim();
}

export async function notifyMilestones(stats, post = fetch) {
  const url = webhookUrl();
  const secret = webhookSecret();
  if (!url || !secret) {
    if (!skipLogged) {
      skipLogged = true;
      console.info("Aviso de hitos omitido: hace falta MILESTONE_WEBHOOK_URL con https y MILESTONE_WEBHOOK_SECRET.");
    }
    return { skipped: true, sent: [] };
  }
  const sent = [];
  const now = Date.now();
  for (const milestone of MILESTONES) {
    if (stats.resolved < milestone) continue;
    await sql(
      "INSERT INTO paper_milestones(milestone, attempts) VALUES ($1, 0) ON CONFLICT (milestone) DO NOTHING",
      [milestone],
    );
    const rows = await sql(
      "SELECT sent_at, attempts, next_attempt_at, sending_at FROM paper_milestones WHERE milestone=$1",
      [milestone],
    );
    const row = rows[0];
    if (!row || row.sent_at) continue;
    if (row.next_attempt_at && Date.parse(row.next_attempt_at) > now) continue;
    const staleBefore = new Date(now - 120_000).toISOString();
    const claimed = await sql(
      `UPDATE paper_milestones
       SET sending_at=$2
       WHERE milestone=$1 AND sent_at IS NULL AND (sending_at IS NULL OR sending_at < $3)
       RETURNING milestone`,
      [milestone, new Date(now).toISOString(), staleBefore],
    );
    if (!claimed.length) continue;
    try {
      const response = await post(url, {
        method: "POST",
        headers: {
          "content-type": "application/json",
          authorization: "Bearer " + secret,
        },
        body: JSON.stringify(milestonePayload(stats, milestone)),
        signal: AbortSignal.timeout(12000),
      });
      if (!response.ok) {
        throw new Error("HTTP " + response.status);
      }
      await sql(
        "UPDATE paper_milestones SET sent_at=$2, sending_at=NULL, last_error=NULL WHERE milestone=$1",
        [milestone, new Date().toISOString()],
      );
      sent.push(milestone);
    } catch (error) {
      const attempts = Number(row.attempts || 0) + 1;
      const wait = backoffSeconds(attempts - 1);
      await sql(
        `UPDATE paper_milestones
         SET attempts=$2, next_attempt_at=$3, sending_at=NULL, last_error=$4
         WHERE milestone=$1 AND sent_at IS NULL`,
        [milestone, attempts, new Date(Date.now() + wait * 1000).toISOString(), String(error?.message || "error").slice(0, 180)],
      );
    }
  }
  return { skipped: false, sent };
}
