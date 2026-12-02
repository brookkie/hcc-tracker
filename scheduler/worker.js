// Cloudflare Worker for the HCC tracker. Three jobs:
//  1. scheduled(): every 5 minutes, asks GitHub to run the tracker workflow (unchanged behaviour).
//  2. POST /report: the tracker sends its result after each check; stored in KV (TRACKER_KV).
//  3. POST /telegram: Telegram webhook for /status, /health, /stats, answering ONLY your chat ID.
//
// Secrets (encrypted, set with `wrangler secret`, never in code):
//   GH_DISPATCH_TOKEN   fine-grained GitHub token: only repo hcc-tracker, Actions: Read and write
//   TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
//   REPORT_TOKEN        shared secret the tracker uses for POST /report
//   TG_WEBHOOK_SECRET   secret Telegram sends in X-Telegram-Bot-Api-Secret-Token
// Plain settings come from wrangler.toml [vars].

const TZ = "America/Chicago";
const STALE_AFTER_MIN = 12; // no report for this long = something is wrong
const MAX_ERRORS = 5;

// ---------- helpers ----------
const enc = new TextEncoder();
function safeEqual(a, b) {
  if (typeof a !== "string" || typeof b !== "string") return false;
  const x = enc.encode(a), y = enc.encode(b);
  if (x.byteLength !== y.byteLength) return false;
  return crypto.subtle.timingSafeEqual(x, y);
}

function fmtTime(ts) {
  if (!ts) return "never";
  return new Date(ts * 1000).toLocaleString("en-US", {
    timeZone: TZ, month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZoneName: "short",
  });
}

function ago(ts, now = Date.now() / 1000) {
  if (!ts) return "never";
  const s = Math.max(0, Math.round(now - ts));
  if (s < 90) return `${s} sec ago`;
  const m = Math.round(s / 60);
  if (m < 90) return `${m} min ago`;
  const h = Math.floor(m / 60);
  if (h < 48) return `${h} h ${m % 60} min ago`;
  return `${Math.floor(h / 24)} days ago`;
}

function localDate(ts) {
  return new Date(ts * 1000).toLocaleDateString("en-CA", { timeZone: TZ }); // YYYY-MM-DD
}

async function loadStats(env) {
  return (await env.TRACKER_KV.get("stats", "json")) || {
    first_report_ts: null, total_success: 0, total_fail: 0,
    last_attempt_ts: null, last_success_ts: null, last_ok: null,
    consecutive_failures: 0, recent_errors: [], today: null, today_success: 0, today_fail: 0,
  };
}

async function tg(env, method, body) {
  const res = await fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/${method}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return res.ok;
}

// ---------- 1. GitHub dispatch (every 5 min) ----------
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
  return { ok: false, status: res.status, text: (await res.text()).slice(0, 300) };
}

async function onScheduled(event, env, ctx) {
  let result;
  try {
    result = await dispatch(env);
  } catch (e) {
    result = { ok: false, status: 0, text: String(e).slice(0, 300) };
  }
  console.log(JSON.stringify({ cron: event.cron, ...result }));

  // Remember scheduler problems for /health (KV write only on failure / first recovery).
  try {
    if (!result.ok) {
      await env.TRACKER_KV.put("dispatch_err", JSON.stringify({ ts: Date.now() / 1000, status: result.status }));
    } else if (await env.TRACKER_KV.get("dispatch_err")) {
      await env.TRACKER_KV.delete("dispatch_err");
    }
  } catch (e) {
    console.log("kv error", String(e));
  }

  if (!result.ok) {
    const minute = new Date(event.scheduledTime).getUTCMinutes();
    if (minute < 5) { // about one warning per hour
      const hint = [401, 403, 404].includes(result.status)
        ? "The GitHub token may be expired or lack permission. Create a new one and update the Worker secret."
        : "GitHub may be having problems; the scheduler keeps retrying every 5 minutes.";
      ctx.waitUntil(tg(env, "sendMessage", {
        chat_id: env.TELEGRAM_CHAT_ID,
        text: `⚠️ Scheduler could not start the HCC tracker (HTTP ${result.status}).\n${hint}`,
      }));
    }
    throw new Error(`dispatch failed: HTTP ${result.status} ${result.text || ""}`);
  }
}

// ---------- 2. POST /report from the tracker ----------
async function onReport(request, env) {
  const auth = request.headers.get("Authorization") || "";
  if (!env.REPORT_TOKEN || !safeEqual(auth, `Bearer ${env.REPORT_TOKEN}`)) {
    return new Response("unauthorized", { status: 401 });
  }
  const text = await request.text();
  if (text.length > 4096) return new Response("too large", { status: 413 });
  let r;
  try { r = JSON.parse(text); } catch { return new Response("bad json", { status: 400 }); }
  if (typeof r.ok !== "boolean" || typeof r.ts !== "number") return new Response("bad report", { status: 400 });

  const s = await loadStats(env);
  const day = localDate(r.ts);
  if (s.today !== day) { s.today = day; s.today_success = 0; s.today_fail = 0; }
  s.first_report_ts = s.first_report_ts || r.ts;
  s.last_attempt_ts = r.ts;
  s.consecutive_failures = Number(r.consecutive_failures) || 0;
  s.last_run_url = typeof r.run_url === "string" ? r.run_url.slice(0, 200) : null;
  if (r.ok) {
    s.total_success += 1; s.today_success += 1;
    s.last_success_ts = r.ts;
    s.last_ok = {
      status: String(r.status ?? ""), seats_text: String(r.seats_text ?? ""),
      open_seats: r.open_seats ?? null, total_seats: r.total_seats ?? null, available: !!r.available,
      instructor: String(r.instructor ?? ""), days_times: String(r.days_times ?? ""),
      room: String(r.room ?? ""), class_number: String(r.class_number ?? ""),
    };
  } else {
    s.total_fail += 1; s.today_fail += 1;
    s.recent_errors = [{ ts: r.ts, msg: String(r.error ?? "unknown error").slice(0, 200) }, ...(s.recent_errors || [])]
      .slice(0, MAX_ERRORS);
  }
  await env.TRACKER_KV.put("stats", JSON.stringify(s));
  return new Response("ok");
}

// ---------- 3. Telegram commands ----------
function header(env) {
  return `${env.COURSE_LABEL}\nClass #${env.CLASS_NUMBER} | ${env.INSTRUCTOR} | ${env.TERM_NAME}`;
}

function seatsLine(ok) {
  if (!ok) return "Seats: unknown (no successful check yet)";
  if (ok.open_seats !== null && ok.total_seats !== null) return `Seats: ${ok.open_seats} of ${ok.total_seats} open`;
  return `Seats: ${ok.seats_text || "unknown"}`;
}

async function cmdStatus(env) {
  const s = await loadStats(env);
  const ok = s.last_ok;
  const icon = ok ? (ok.available ? "🟢 OPEN" : "🔴 " + ok.status.toUpperCase()) : "⚪ UNKNOWN";
  return [
    `📋 Status: ${icon}`,
    header(env),
    seatsLine(ok),
    ok ? `${ok.days_times} | ${ok.room}` : "",
    "",
    `Last successful check: ${fmtTime(s.last_success_ts)} (${ago(s.last_success_ts)})`,
    `Last check attempt: ${ago(s.last_attempt_ts)}`,
    ok && ok.available ? "\nGo enroll yourself in MyEagle now." : "",
  ].filter((l) => l !== "").join("\n");
}

async function cmdHealth(env) {
  const s = await loadStats(env);
  const dErr = await env.TRACKER_KV.get("dispatch_err", "json");
  const now = Date.now() / 1000;
  const problems = [];
  if (!s.last_attempt_ts) problems.push("No check has reported yet.");
  else if (now - s.last_attempt_ts > STALE_AFTER_MIN * 60)
    problems.push(`No check for ${ago(s.last_attempt_ts, now).replace(" ago", "")} (expected every 5 min).`);
  if (s.consecutive_failures > 0) problems.push(`Last ${s.consecutive_failures} check(s) failed.`);
  if (dErr) problems.push(`Scheduler could not start GitHub runs (HTTP ${dErr.status}, ${ago(dErr.ts, now)}).`);
  const verdict = problems.length ? "⚠️ Needs attention" : "✅ Working normally";
  const lines = [
    `🩺 Health: ${verdict}`,
    `Last check attempt: ${ago(s.last_attempt_ts, now)}`,
    `Last successful check: ${fmtTime(s.last_success_ts)} (${ago(s.last_success_ts, now)})`,
    `Failures in a row: ${s.consecutive_failures}`,
    `Scheduler (Cloudflare → GitHub): ${dErr ? "❌ failing" : "✅ OK"}`,
  ];
  if (problems.length) lines.push("", ...problems.map((p) => "• " + p));
  if (s.recent_errors?.length) lines.push("", `Latest error (${ago(s.recent_errors[0].ts, now)}): ${s.recent_errors[0].msg}`);
  return lines.join("\n");
}

async function cmdStats(env) {
  const s = await loadStats(env);
  const total = s.total_success + s.total_fail;
  const rate = total ? ((s.total_success / total) * 100).toFixed(1) + "%" : "n/a";
  const lines = [
    "📊 Stats",
    `Successful checks: ${s.total_success}`,
    `Failed checks: ${s.total_fail}`,
    `Success rate: ${rate}`,
    `Today: ${s.today_success} ok, ${s.today_fail} failed`,
    `Counting since: ${fmtTime(s.first_report_ts)}`,
    `Last successful check: ${ago(s.last_success_ts)}`,
    "",
    "Recent errors:",
  ];
  if (!s.recent_errors?.length) lines.push("none 🎉");
  else for (const e of s.recent_errors) lines.push(`• ${fmtTime(e.ts)}: ${e.msg}`);
  return lines.join("\n");
}

const HELP =
  "Commands:\n/status: seat availability and last check\n/health: is the tracker working?\n/stats: totals and recent errors";

async function onTelegram(request, env) {
  const secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token") || "";
  if (!env.TG_WEBHOOK_SECRET || !safeEqual(secret, env.TG_WEBHOOK_SECRET)) {
    return new Response("unauthorized", { status: 401 });
  }
  let update;
  try { update = await request.json(); } catch { return new Response("ok"); }
  const msg = update.message || update.edited_message;
  const chatId = msg?.chat?.id;
  // Only your chat. Anyone else is ignored silently (still 200 so Telegram doesn't retry).
  if (chatId === undefined || String(chatId) !== String(env.TELEGRAM_CHAT_ID)) {
    console.log("ignored message from another chat");
    return new Response("ok");
  }
  const cmd = (msg.text || "").trim().split(/\s+/)[0].split("@")[0].toLowerCase();
  let reply;
  try {
    if (cmd === "/status") reply = await cmdStatus(env);
    else if (cmd === "/health") reply = await cmdHealth(env);
    else if (cmd === "/stats") reply = await cmdStats(env);
    else if (cmd === "/start" || cmd === "/help") reply = HELP;
    else reply = "I only understand commands.\n" + HELP;
  } catch (e) {
    reply = "Sorry, I couldn't read the tracker data right now: " + String(e).slice(0, 100);
  }
  const sent = await tg(env, "sendMessage", { chat_id: env.TELEGRAM_CHAT_ID, text: reply, disable_web_page_preview: true });
  console.log(JSON.stringify({ command: cmd, replied: sent }));
  return new Response("ok");
}

export default {
  async scheduled(event, env, ctx) {
    return onScheduled(event, env, ctx);
  },

  async fetch(request, env) {
    const { pathname } = new URL(request.url);
    if (request.method === "POST" && pathname === "/report") return onReport(request, env);
    if (request.method === "POST" && pathname === "/telegram") return onTelegram(request, env);
    return new Response("Not found\n", { status: 404 });
  },
};
