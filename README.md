# HCC Class Seat Tracker: ENGR 2301 (#18807, Wei Li, Spring 2027)

This bot checks HCC's **public** class search for you. When a seat opens in class **18807**,
it sends a Telegram message to your phone.

- It **only watches**. It never logs in, never adds the class to a cart and never enrolls you.
  You enroll yourself in MyEagle after the alert.
- It checks every 5 minutes, using a new guest session for each check.
- It sends **one** alert when the class opens, with no repeats. If the class closes and opens
  again later, it alerts you again.
- It sends a **daily check-in at 8 AM** (Houston time) so you know it's still running.
- If checks fail 3 times in a row (site down, page layout changed and so on), it sends **one**
  warning, then a "recovered" message when it works again.
- It slows down automatically when HCC has problems (waits 5 → 10 → 20 → 30 min between tries).

### What was verified on the real site (Dec 2, 2026)
| Check | Result |
|---|---|
| Works without logging in | ✅ Guest access works |
| Term "Spring 2027" → search "18807" | ✅ Finds ENGR 2301 |
| Section row read | ✅ Status **Closed**, Seats **Closed**, Wei Li, Tue/Thu 6:00–7:50 PM, Alief‑Hayes |
| Open-class format (tested on section 18803) | ✅ `Open Seats 10 of 14` → "Available" |
| Bad class number | ✅ Reported as an error, with a screenshot saved |
| robots.txt | Not present (404), so HCC posts no crawling rules. One visit per 5 min is very light. |

---

## Step 1: Create your Telegram bot (5 minutes, free)

1. Install **Telegram** on your phone and sign in.
2. In Telegram's search bar, search for **@BotFather** (it has a blue check mark). Open it and tap **Start**.
3. Send: `/newbot`
4. Give it a name, e.g. `My HCC Tracker`.
5. Give it a username that ends in `bot`, e.g. `myhcc18807_bot`.
6. BotFather replies with a **token** that looks like `8123456789:AAH...xyz`.
   **This is a password. Don't share it or post it anywhere.**
7. Search for **your new bot** by its username, open it, and tap **Start** (or send "hi").
   *A bot can't message you until you've messaged it first.*
8. Find your **chat ID**: on your computer, open this link in a browser, with your token in place of `<TOKEN>`:
   `https://api.telegram.org/bot<TOKEN>/getUpdates`
   Look for `"chat":{"id":123456789`. That number is your **chat ID**.
   (If you see `"result":[]`, send your bot another message and refresh.)

> If your token ever leaks: in BotFather send `/revoke`, pick the bot and use the new token.

---

## Step 2 (optional): Test on your Windows PC

Python and Playwright are already installed on this PC. Open PowerShell **in this project folder**.

1. Copy `.env.example` to `.env`, then open `.env` in Notepad and paste your token and chat ID:
   ```powershell
   Copy-Item .env.example .env
   ```
   ```powershell
   notepad .env
   ```
2. Send a test message to your phone:
   ```powershell
   & "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -m tracker --test-telegram
   ```
3. Do one real check of the class (sends nothing):
   ```powershell
   & "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -m tracker --dry-run
   ```

You don't have to leave anything running on your PC. The cloud does that (next step).

---

## Step 3: Put it in the cloud (pick ONE)

| | **Option A: GitHub Actions** | **Option B: Oracle Cloud free VM + Docker** |
|---|---|---|
| Cost | Free | Free ("Always Free" tier) |
| Credit card | ❌ Not needed | ⚠️ Needed for identity check (not charged if you stay on Always Free) |
| Difficulty | Easy, all in the browser | Medium: some copy-paste terminal commands |
| Check timing | Every 5 min *on paper*. GitHub often runs scheduled jobs late (gaps of 5–20 min are normal) | Exactly every 5 min, 24/7 |
| Auto-restart | Each run is fresh, so there's nothing to crash | Docker `restart: unless-stopped` + built-in watchdog |
| Laptop can be off | ✅ | ✅ |

**Recommendation:** start with **Option A** today, since it takes about 10 minutes. If you want
tighter timing (seats can go fast), set up **Option B** as well. Running both is fine,
but you'll get two alerts.

### What's actually running (set up Dec 2, 2026)
- **Trigger:** a free Cloudflare Worker (`scheduler/`) with a `*/5 * * * *` Cron Trigger calls GitHub's
  `workflow_dispatch` API every 5 minutes. GitHub's own `schedule:` is kept only as a backup, because it
  started **zero** runs during the first hour of testing.
- **Worker secrets (encrypted in Cloudflare):** `GH_DISPATCH_TOKEN` (a fine-grained token for **only** `hcc-tracker`,
  **Actions: Read and write**, expires after 180 days) plus the Telegram token and chat ID, used only to warn you if triggering fails.
- **Duplicate guard:** a run that starts within 150 s of the previous check skips without contacting HCC.
- **When the GitHub token expires:** you'll get a ⚠️ "Scheduler could not start" message. Regenerate the token,
  paste it into `.env` after `GH_DISPATCH_TOKEN=`, then from the project folder run:
  `python tools/worker_secrets_to_json.py s.json; cd scheduler; npx wrangler secret bulk ../s.json; cd ..; del s.json`
- **Telegram commands (answer only your chat ID):** `/status` (seat availability, last successful check and how long ago),
  `/health` (✅ or ⚠️, failures in a row, scheduler status), `/stats` (totals, success rate, today, last 5 errors).
  How it works: after each check the tracker POSTs a small report to the Worker's `/report` (protected by
  `REPORT_TOKEN`), and the Worker stores the totals in Cloudflare KV. Telegram delivers your commands to `/telegram`, which is
  checked with `TG_WEBHOOK_SECRET` and your chat ID. Messages from anyone else are ignored.
  If you ever change the bot token: `python tools/setup_telegram_commands.py https://<worker>.workers.dev`.
  (While the webhook is on, `tools/find_chat_id.py` can't read messages. Telegram allows only one of the two.)
- **Free-plan budget:** roughly 290 KV writes a day (limit 1,000) and about 290 Worker requests a day (limit 100,000).
- **To stop everything:** Cloudflare dashboard → Workers → hcc-tracker-scheduler → delete (or Settings → Triggers → remove the cron),
  and GitHub → Actions → HCC class tracker → ⋯ → Disable workflow.

### Option A: GitHub Actions (no credit card), **the one in use**

**Costs:** standard runners are free for **public** repos. A private repo would use up GitHub Free's
$12/month allowance in about 4 days. Without a card on file, GitHub blocks further usage
instead of charging you.
**Policy note:** GitHub's Actions terms discourage uses "unrelated to" the repo's software project.
A personal monitor that runs this repo's own code is a gray area, and GitHub could switch off Actions
for the repo. That wouldn't cost money, but the tracker would stop.
**Testing mode:** set the repo variable `STATUS_PING` to `1` (Settings → Secrets and variables →
Actions → Variables) to get a Telegram message on *every* check. Delete it afterwards to go back to quiet mode.

Manual setup, if you're not using the GitHub CLI:

1. Create a free account at https://github.com.
2. Click **+ → New repository**. Name it `hcc-tracker` and choose **Public**.
   (Public repos get unlimited free Actions minutes. Your token stays private because it goes in
   *Secrets*, which nobody can see, and `.env` is never uploaded.)
   Tick **Add a README file**, then click **Create repository**.
3. Upload the files: click **Add file → Upload files** and drag in the
   `tracker` folder, `tests` folder, `requirements.txt`, `Dockerfile`, `docker-compose.yml`,
   `.env.example`, `.gitignore` and this `README.md`. Click **Commit changes**.
   **Do NOT upload `.env`.**
4. The workflow file sits in a hidden folder, so create it by hand:
   **Add file → Create new file**, name it exactly `.github/workflows/tracker.yml`,
   paste in the contents of `.github/workflows/tracker.yml` from this project and click **Commit changes**.
5. Add your secrets: **Settings → Secrets and variables → Actions → New repository secret**
   - Name `TELEGRAM_BOT_TOKEN`, value = your token
   - Name `TELEGRAM_CHAT_ID`, value = your chat ID
6. Open the **Actions** tab. If asked, click **"I understand my workflows, go ahead and enable them"**.
   Click **HCC class tracker → Run workflow** to test it now.
   A green check ✅ means it worked. You'll get the daily check-in message on the first run after 8 AM.
7. That's it. It now runs about every 5 minutes, even with your laptop off.

Notes:
- GitHub turns off scheduled workflows after **60 days without any change to the repo**, and
  emails you first. If that happens, open **Actions** and click **Enable workflow**, or make any small edit.
- If something breaks, open the failed run in **Actions** and download **debug-…** to see a screenshot.

### Option B: Oracle Cloud Always Free VM with Docker (true 24/7)

1. Sign up at https://www.oracle.com/cloud/free/. Pick a home region close to you (e.g. *US East (Ashburn)*).
   They ask for a card **only to verify identity**. Always Free resources are never charged.
   **Don't click "Upgrade to Pay As You Go."**
2. **Create a VM instance** (Compute → Instances → Create):
   - Image: **Ubuntu 24.04**
   - Shape: **VM.Standard.E2.1.Micro** (Always Free) *or* **Ampere A1.Flex** with 1 OCPU / 6 GB (also Always Free)
   - Make sure the Always Free badge shows.
   - **Download the private SSH key** (save it as `C:\Users\<you>\oracle.key`). Click **Create**.
3. Copy the instance's **Public IP address**, then connect from PowerShell on your PC:
   ```powershell
   ssh -i $HOME\oracle.key ubuntu@YOUR_PUBLIC_IP
   ```
4. On the server, paste these lines one at a time:
   ```bash
   curl -fsSL https://get.docker.com | sudo sh
   sudo usermod -aG docker ubuntu && newgrp docker
   # 2 GB swap so Chromium never runs out of memory on the 1 GB machine
   sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
   echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
   ```
5. Get the project onto the server. If you did Option A, copy your repo's URL:
   ```bash
   git clone https://github.com/YOUR_NAME/hcc-tracker.git && cd hcc-tracker
   ```
   (No GitHub? From PowerShell on your PC: `scp -i $HOME\oracle.key -r . ubuntu@YOUR_PUBLIC_IP:~/hcc-tracker`)
6. Create the secrets file **on the server**:
   ```bash
   cp .env.example .env
   nano .env        # paste token + chat id, then Ctrl+O, Enter, Ctrl+X
   chmod 600 .env
   ```
7. Start it:
   ```bash
   docker compose up -d --build
   docker compose logs -f      # watch it work; Ctrl+C to stop watching (bot keeps running)
   ```
   You'll get a "🤖 Tracker started" message on Telegram. You can now close everything and turn off your laptop.

Useful commands on the server:
```bash
docker compose ps                 # is it running / healthy?
docker compose logs --tail 50     # recent activity
docker compose restart            # restart
docker compose down               # stop for good (e.g. once you're enrolled)
git pull && docker compose up -d --build   # update after changing code
```
Docker restarts the bot if it crashes and starts it again when the server reboots.
A built-in watchdog also restarts it if it ever freezes for 45 minutes.

---

## Settings (in `.env` or GitHub Secrets)

| Name | Default | Meaning |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | (required) | From BotFather |
| `TELEGRAM_CHAT_ID` | (required) | From getUpdates |
| `CLASS_NUMBER` | `18807` | Class to watch |
| `TERM_NAME` | `Spring 2027` | Must match the term link text on HCC's site exactly |
| `CHECK_INTERVAL_MINUTES` | `5` | Can't go below 5 |
| `DAILY_HEARTBEAT_HOUR` | `8` | Hour for daily check-in (0–23) |
| `TIMEZONE` | `America/Chicago` | Houston time |
| `FAILURES_BEFORE_ALERT` | `3` | Failed checks before the warning message |

## Messages you might get
- 🚨 **SEAT AVAILABLE**: go to MyEagle and enroll right away.
- 🔒 **No longer available**: it filled again. The bot keeps watching.
- ℹ️ **Status changed**: e.g. Closed → Wait List.
- 💚 **Daily check-in**: all good. 🟠 means it's running but currently failing.
- ⚠️ **Tracker problem**: checks keep failing. If it says the page may have changed,
  the HCC site was redesigned and the code needs an update.
- ✅ **Recovered**: working again.

**No daily check-in by about 9 AM?** The bot itself is down. Check the GitHub Actions tab or `docker compose ps`.

## Project files
```
tracker/config.py    settings (from .env / environment)
tracker/scraper.py   Playwright: opens HCC, picks term, searches, reads the seat row
tracker/notifier.py  sends Telegram messages
tracker/state.py     remembers what was already sent (no duplicates)
tracker/main.py      the loop: check → alert → daily check-in → back-off on errors
tests/test_logic.py  offline tests of the alert rules
Dockerfile, docker-compose.yml, .github/workflows/tracker.yml   deployment
```

Run the offline tests:
```powershell
& "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -m unittest discover -s tests -t . -v
```

When you're enrolled (or the semester starts), turn the tracker off. On GitHub: **Actions → HCC class tracker → ⋯ → Disable workflow**. On Oracle: `docker compose down`.
