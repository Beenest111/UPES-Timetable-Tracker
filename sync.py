"""MyUPES timetable -> Google Calendar, with a Telegram message whenever it changes.

MyUPES logins need a captcha, so the bot never logs in. It reuses the 7-day "Remember me" session
you create yourself (UPES_TOKEN secret) and reminds you on Telegram before that session runs out.
The Google Calendar is the only state: each class gets an event id hashed from all its details,
so a moved/cancelled/re-roomed class shows up as one removal and/or one addition.
Run logs may be public, so they only ever show counts: class details go to Telegram and your calendar.
"""
import base64
import hashlib
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import requests
from google.auth.transport.requests import AuthorizedSession
from google.oauth2 import service_account

API_URL = "https://myupes-beta.upes.ac.in/apigateway/api/timetable"  # the whole semester in one response
SECRETS = ["UPES_TOKEN", "UPES_STUDENT_ID", "GOOGLE_SERVICE_ACCOUNT", "GOOGLE_CALENDAR_ID",
           "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"]
PORTAL_HEADERS = {  # the same for every visitor, copied from the portal page's own requests
    "x-applicationname": "connectportal", "x-appsecret": "ku7GUMtyT8er51rTfTc7HC", "x-requestfrom": "web",
    "Origin": "https://myupes-beta.upes.ac.in",
    "Referer": "https://myupes-beta.upes.ac.in/connectportal/user/student/curriculum-scheduling"}
IST = timezone(timedelta(hours=5, minutes=30))
TAG = "src=myupes"  # marks events this script owns; anything else in the calendar is left alone
REFRESH = ("To refresh: log in to MyUPES with 'Remember me' ticked, in the browser that has the Tampermonkey script. "
           "It hands the new session to the bot by itself; wait for the ✅ note in the corner of the page.")


def token_expiry(token):
    p = token.split(".")[1]
    return datetime.fromtimestamp(json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))["exp"], IST)


def fetch(token):
    """Your timetable slots, fetched with your own session; None once that session has ended."""
    student = os.environ["UPES_STUDENT_ID"].strip()
    r = requests.post(API_URL, timeout=60,
                      json={"ActivityCode": "student", "TimeTableContextDetails": {"StudentCode": student}},
                      headers={**PORTAL_HEADERS, "Authorization": f"Bearer {token}", "x-studentUniqueId": student})
    if r.status_code in (401, 403):
        print(f"MyUPES refused the session (HTTP {r.status_code}).")
        return None
    r.raise_for_status()
    data = r.json()
    if not isinstance(data, list):
        sys.exit(f"Unexpected answer from MyUPES (a {type(data).__name__}, not a list of classes).")
    if not data:  # MyUPES answers an invalid session with an empty list, not an error
        print("MyUPES returned an empty timetable, which is how it answers a session it no longer accepts.")
        return None
    return data


def parse(slots):
    """Portal slots -> (upcoming events, window start, window end). Past classes are left alone in the calendar."""
    today = datetime.now(IST).replace(hour=0, minute=0, second=0, microsecond=0)
    events = []
    for s in slots:
        if s.get("IsCancelledSlot"):
            continue  # dropping it makes the calendar remove it and Telegram report it
        start, end = (datetime.strptime(f"{s['SlotDate']} {s[k]}", "%Y-%b-%d %I:%M %p").replace(tzinfo=IST)
                      for k in ("SlotStartTime", "SlotEndTime"))
        if start < today:
            continue
        venue = s.get("FloorPlanDetails") or {}
        events.append({
            "title": ", ".join(m["ModuleName"] for m in s.get("ModuleList") or []) or "Class",
            "start": start.isoformat(), "end": end.isoformat(),
            "location": venue.get("VenueName") or "",
            "teacher": ", ".join(" ".join(t["Name"].split()) for t in s.get("TeacherList") or []),
            "link": venue.get("MeetingLink") or "",
        })
    return events, today.isoformat(), (today + timedelta(days=366)).isoformat()


def event_id(e):
    return hashlib.sha1(json.dumps(e, sort_keys=True).encode()).hexdigest()  # hex is valid Google event-id charset


def line(e):
    s, t = datetime.fromisoformat(e["start"]), datetime.fromisoformat(e["end"])
    return f"{s:%a %d %b %H:%M}–{t:%H:%M} " + " · ".join(filter(None, [e["title"], e.get("location"), e.get("teacher")]))


def sync(events, t0, t1):
    if not events:  # semester over, or a portal glitch: never wipe the calendar over an empty answer
        print("No upcoming classes from the portal; calendar left untouched.")
        return None
    creds = service_account.Credentials.from_service_account_info(
        json.loads(os.environ["GOOGLE_SERVICE_ACCOUNT"]), scopes=["https://www.googleapis.com/auth/calendar.events"])
    g = AuthorizedSession(creds)
    url = f"https://www.googleapis.com/calendar/v3/calendars/{requests.utils.quote(os.environ['GOOGLE_CALENDAR_ID'])}/events"

    have, page = {}, None
    while True:  # Google may split the list into pages (even empty ones), so read them all before deciding anything
        r = g.get(url, params={"privateExtendedProperty": TAG, "timeMin": t0, "timeMax": t1,
                               "singleEvents": "true", "maxResults": 2500, "pageToken": page})
        r.raise_for_status()
        have.update((x["id"], x) for x in r.json().get("items", []))
        if not (page := r.json().get("nextPageToken")):
            break
    want = {event_id(e): e for e in events}
    print(f"Portal: {len(want)} upcoming classes. Calendar: {len(have)}. "
          f"Adding {len(want.keys() - have.keys())}, removing {len(have.keys() - want.keys())}.")

    for k in want.keys() - have.keys():
        e = want[k]
        body = {"id": k, "summary": e["title"], "location": e["location"],
                "description": "\n".join(filter(None, [e["teacher"], e["link"] and f"Join: {e['link']}"])),
                "start": {"dateTime": e["start"], "timeZone": "Asia/Kolkata"},
                "end": {"dateTime": e["end"], "timeZone": "Asia/Kolkata"},
                "status": "confirmed", "extendedProperties": {"private": {"src": "myupes", "teacher": e["teacher"]}}}
        r = g.post(url, json=body)
        if r.status_code == 409:  # id belongs to an event deleted earlier (class came back) -> restore it
            r = g.put(f"{url}/{k}", json=body)
        r.raise_for_status()
    for k in have.keys() - want.keys():
        g.delete(f"{url}/{k}").raise_for_status()

    if not have:
        return f"✅ Timetable sync is live: {len(want)} upcoming classes are in your calendar."
    added = [want[k] for k in want.keys() - have.keys()]
    removed = [{"title": x.get("summary", ""), "start": x["start"]["dateTime"], "end": x["end"]["dateTime"],
                "location": x.get("location", ""),
                "teacher": x.get("extendedProperties", {}).get("private", {}).get("teacher", "")}
               for k, x in have.items() if k not in want]
    same = {line(e) for e in added} & {line(e) for e in removed}  # only the Teams link changed: not worth a message
    changes = sorted([(datetime.fromisoformat(e["start"]), 0, "➖ " + line(e)) for e in removed if line(e) not in same] +
                     [(datetime.fromisoformat(e["start"]), 1, "➕ " + line(e)) for e in added if line(e) not in same])
    return "📅 Timetable changed\n" + "\n".join(c[2] for c in changes) if changes else None


def notify(text):
    requests.post(f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/sendMessage",
                  data={"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": text[:4096]},  # Telegram's max length
                  timeout=20).raise_for_status()


def main():
    missing = [k for k in SECRETS if not os.environ.get(k, "").strip()]
    if len(missing) == len(SECRETS):  # a fresh copy nobody has set up: stay quiet instead of failing every 2 hours
        return print("Not set up yet: add the repository secrets listed in README.md.")
    if missing:
        sys.exit("Missing repository secrets: " + ", ".join(missing))
    token = os.environ["UPES_TOKEN"].strip()
    try:
        ends = token_expiry(token)
    except Exception:
        sys.exit("UPES_TOKEN isn't a MyUPES session (a session starts with 'eyJ'). Log in to MyUPES in the browser "
                 "with the Tampermonkey script and it replaces it by itself.")
    now = datetime.now(IST)
    reminder_run = 7 <= now.hour < 9 or os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"  # ~8 am run, or manual
    slots = fetch(token) if ends > now else None
    if slots is None:
        print("MyUPES session has ended. " + REFRESH)
        if reminder_run:
            notify("🔑 Your MyUPES session has ended, so your timetable isn't syncing.\n" + REFRESH)
        sys.exit(0)  # expected, not a bug: no GitHub failure email every 2 hours
    msgs = [sync(*parse(slots))]
    if reminder_run and ends - now < timedelta(hours=30):  # any 30h window contains one ~8 am run
        msgs.append(f"⏳ Your MyUPES session ends {ends:%a %d %b, %I:%M %p}.\n" + REFRESH)
    msg = "\n\n".join(filter(None, msgs))
    if msg:
        notify(msg)
    print("Sent the details to Telegram." if msg else "No changes.")  # never the details themselves: logs may be public


if __name__ == "__main__":
    try:
        main()
    except requests.RequestException as e:  # name the service only: URLs can hold your calendar id or bot token
        sys.exit(f"{type(e).__name__} {getattr(e.response, 'status_code', '')} from "
                 f"{urlsplit(getattr(e.request, 'url', '') or '').hostname}")
