# MyUPES timetable → Google Calendar + Telegram

Every ~2 hours (6 am–10 pm IST), GitHub Actions reads your MyUPES timetable, keeps a Google Calendar in sync
with it, and messages you on Telegram when a class is added, cancelled, moved or changes room.
Your laptop can stay off.

> Unofficial and not affiliated with UPES. It only reads your own timetable, with your own login.

## How it works
- MyUPES logins need a captcha, so the bot **never logs in** and never sees your password. It borrows the
  7-day **"Remember me"** session you create when you log in yourself.
- A small browser script (Tampermonkey) notices each new login and stores the session, encrypted, as a
  GitHub secret in your copy of this repo. Once a week all you do is log in to MyUPES.
- Telegram reminds you the morning before the session runs out.
- Run logs only ever show counts ("Adding 1, removing 1"). Class details go only to your Telegram and calendar.

## Setup (about 30 minutes, once)

### 1. Make your own copy
Click **Use this template → Create a new repository**. Name it (e.g. `myupes-timetable-sync`) and pick:
- **Private** (recommended): your run logs stay private too.
- **Public** also works: logs show only counts, and a weekly check adds an empty commit when needed, because
  GitHub pauses scheduled workflows in public repos after 60 days without a commit.

If you forked instead, open your fork's **Actions** tab and enable workflows (forks start with them off).

### 2. Google Calendar
1. In Google Calendar: **Settings → Add calendar → Create new calendar** → name it `UPES Timetable`.
2. At [console.cloud.google.com](https://console.cloud.google.com): create a project →
   **APIs & Services → Library → Google Calendar API → Enable** (free, no billing needed).
3. **IAM & Admin → Service Accounts → Create service account** (any name, skip the optional steps) → open it →
   **Keys → Add key → Create new key → JSON**. A `.json` file downloads. Treat it like a password.
4. `UPES Timetable` settings → **Share with specific people** → add the `client_email` from that file →
   **Make changes to events**.
5. Same page → **Integrate calendar** → copy the **Calendar ID**.

### 3. Telegram
1. Message **@BotFather** → `/newbot` → follow the prompts → copy the **token**.
2. Open your new bot, tap **Start** and send it any message.
3. Open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser → copy the number after
   `"chat":{"id":`. That's your **chat ID**.

### 4. Your MyUPES student ID
1. Log in to MyUPES in Chrome, Edge or Brave and press **F12** → **Network** tab → **Fetch/XHR** filter.
2. Open your **Timetable** page. Click the request named **timetable** → **Headers**.
3. Under **Request Headers**, copy the value of `x-studentUniqueId`, a long ID with dashes like
   `1a2b3c4d-1111-2222-3333-444455556666`. It never changes.

### 5. Repository secrets
Your copy → **Settings → Secrets and variables → Actions → New repository secret**, one per row:

| Name | Value |
|---|---|
| `UPES_STUDENT_ID` | from step 4 |
| `GOOGLE_SERVICE_ACCOUNT` | the entire contents of the `.json` file from step 2.3 |
| `GOOGLE_CALENDAR_ID` | from step 2.5 |
| `TELEGRAM_BOT_TOKEN` | from step 3.1 |
| `TELEGRAM_CHAT_ID` | from step 3.3 |

`UPES_TOKEN` (your session) is added by the browser script in step 6.

### 6. Browser script
1. **GitHub token for the script:** github.com → your photo → **Settings → Developer settings →
   Personal access tokens → Fine-grained tokens → Generate new token**.
   - Expiration: the longest offered.
   - Repository access: **Only select repositories** → your copy of this repo.
   - Permissions → Repository permissions → **Secrets → Read and write**. Nothing else.
   - **Generate token** and copy it (starts with `github_pat_`).
2. **Tampermonkey:** install it from the Chrome Web Store. Open `chrome://extensions` (or `brave://extensions`)
   → **Tampermonkey → Details** → turn on **Allow User Scripts**.
3. Tampermonkey icon → **Create a new script** → delete the sample → paste all of `upes-session.user.js`.
4. Change the `REPO` line to your copy, e.g. `const REPO = "your-github-username/myupes-timetable-sync";`
   → **File → Save**.
5. Log in to MyUPES with **Remember me** ticked. A box at the top of the window asks for the GitHub token:
   paste it (asked only once). A ✅ note in the page's corner confirms the bot has your session.

The script only runs on MyUPES, only talks to GitHub, and keeps the GitHub token inside Tampermonkey.
Never put a token into `upes-session.user.js` itself.

### 7. First run
**Actions → Sync timetable → Run workflow.** Within a minute you should get "✅ Timetable sync is live" on
Telegram and see your classes in Google Calendar.

## Weekly (about 30 seconds)
When Telegram says **⏳ session ends…** or **🔑 session has ended**: log in to MyUPES with **Remember me**
ticked, in the browser with the script, and wait for the ✅ note. Afterwards close the tab rather than clicking
**Logout**: logging out can end the session the bot is using.

## Good to know
- **Reminder before each class:** Google Calendar → Settings → **UPES Timetable** → **Event notifications** →
  add one (e.g. 10 minutes before).
- A moved or re-roomed class shows as `➖ old` then `➕ new`; a cancelled class shows as `➖`.
- Online classes get their Teams link in the calendar event's description.
- Past classes stay in the calendar; only upcoming ones are kept in sync. Between semesters it does nothing.
- 🔑 days early means MyUPES ended the session (e.g. after a logout or password change): log in again.
- ⚠️ on MyUPES instead of ✅: the note says why. Usually the GitHub token is wrong, expired, or missing the
  Secrets permission; make a new one and the script asks for it again.
- A copy without secrets stays quiet ("Not set up yet") instead of failing every 2 hours.
- Change the schedule in `.github/workflows/sync.yml` (times are UTC; IST = UTC + 5:30).
- Self-check after editing: `pip install -r requirements.txt && python test_sync.py`.
