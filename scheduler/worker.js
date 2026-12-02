// Cloudflare Worker: every 5 minutes, asks GitHub to run the tracker workflow.
// It never touches HCC itself; it only presses GitHub's "Run workflow" button via the API.
//
// Secrets (encrypted, set with `wrangler secret`, never in code):
//   GH_DISPATCH_TOKEN  fine-grained GitHub token: ONLY repo hcc-tracker, ONLY "Actions: Read and write"
//   TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID  used only to warn you if triggering stops working
// Plain settings come from wrangler.toml [vars].

async function dispatch(env) {
  const url = `https://api.github.com/repos/${env.GH_OWNER}/${env.GH_REPO}/actions/workflows/${env.GH_WORKFLOW}/dispatches`;
  const res = await fetch(url, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.GH_DISPATCH_TOKEN}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "hcc-tracker-scheduler",
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ ref: env.GH_REF }),
  });
  if (res.status >= 200 && res.status < 300) return { ok: true, status: res.status };
  const text = (await res.text()).slice(0, 300);
  return { ok: false, status: res.status, text };
}

async function warn(env, message) {
  if (!env.TELEGRAM_BOT_TOKEN || !env.TELEGRAM_CHAT_ID) return;
  await fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/sendMessage`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ chat_id: env.TELEGRAM_CHAT_ID, text: message }),
  });
}

export default {
  async scheduled(event, env, ctx) {
    let result;
    try {
      result = await dispatch(env);
    } catch (e) {
      result = { ok: false, status: 0, text: String(e).slice(0, 300) };
    }
    console.log(JSON.stringify({ cron: event.cron, ...result }));
    if (!result.ok) {
      // No database here, so limit warnings to roughly one per hour (the run near :00).
      const minute = new Date(event.scheduledTime).getUTCMinutes();
      if (minute < 5) {
        const hint =
          result.status === 401 || result.status === 403 || result.status === 404
            ? "The GitHub token may be expired or lack permission. Create a new one and update the Worker secret."
            : "GitHub may be having problems; the scheduler keeps retrying every 5 minutes.";
        ctx.waitUntil(
          warn(env, `⚠️ Scheduler could not start the HCC tracker (HTTP ${result.status}).\n${hint}`)
        );
      }
      throw new Error(`dispatch failed: HTTP ${result.status} ${result.text || ""}`);
    }
  },

  // The public URL does nothing, so nobody can trigger runs through it.
  async fetch() {
    return new Response("HCC tracker scheduler is running.\n", { status: 200 });
  },
};
