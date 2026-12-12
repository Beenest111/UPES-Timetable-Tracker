"""Offline self-check: python test_sync.py (no network, no credentials)."""
import base64
import contextlib
import io
import json
import os
import runpy
from datetime import datetime, timedelta
from unittest import mock

import requests

import sync


# --- parser, on entries shaped exactly like the MyUPES /api/timetable response ---
def slot(date, start, end, module, venue, teachers, link="", cancelled=False):
    return {"SlotDate": date, "SlotStartTime": start, "SlotEndTime": end, "IsCancelledSlot": cancelled,
            "ModuleList": [{"ModuleName": module}], "TeacherList": [{"Name": t} for t in teachers],
            "FloorPlanDetails": {"VenueName": venue, "MeetingLink": link}}

events, t0, t1 = sync.parse([
    slot("2099-Aug-04", "01:00 PM", "01:55 PM", "Physics Lab", "Room 101", ["Teacher  One"]),
    slot("2099-Aug-05", "09:05 AM", "10:00 AM", "Maths", "MS Teams", ["A  B", "C D"], "https://teams/x"),
    slot("2099-Aug-06", "10:05 AM", "11:00 AM", "Cancelled one", "Room 1", ["X"], cancelled=True),
    slot("2020-Aug-04", "10:05 AM", "11:00 AM", "Long past", "Room 1", ["X"]),
])
assert [e["title"] for e in events] == ["Physics Lab", "Maths"], events
assert events[0] == {"title": "Physics Lab", "start": "2099-08-04T13:00:00+05:30", "end": "2099-08-04T13:55:00+05:30",
                     "location": "Room 101", "teacher": "Teacher One", "link": ""}, events[0]
assert events[1]["teacher"] == "A B, C D" and events[1]["link"] == "https://teams/x"
assert t0.endswith("T00:00:00+05:30") and t0 < t1

# --- calendar sync against a fake Google Calendar ---
SETUP = dict(GOOGLE_SERVICE_ACCOUNT="{}", GOOGLE_CALENDAR_ID="mycal@group.calendar.google.com",
             TELEGRAM_BOT_TOKEN="t", TELEGRAM_CHAT_ID="1", UPES_STUDENT_ID="student-uuid")
os.environ.update(SETUP)
A = {"title": "Operating Systems", "start": "2026-09-29T09:05:00+05:30", "end": "2026-09-29T10:00:00+05:30",
     "location": "11203", "teacher": "Dr X", "link": ""}
B = {**A, "title": "DBMS", "start": "2026-09-29T10:05:00+05:30", "end": "2026-09-29T11:00:00+05:30"}
A_moved = {**A, "start": "2026-09-29T14:05:00+05:30", "end": "2026-09-29T15:00:00+05:30"}
B_new_link = {**B, "link": "https://teams/new"}
W = ("2026-09-29T00:00:00+05:30", "2027-09-30T00:00:00+05:30")


class FakeCal:
    """Just enough of the Calendar events API: list / insert (409 on reused id) / update / delete."""
    def __init__(self):
        self.events, self.deleted = {}, set()

    def _resp(self, code, body=None):
        r = mock.Mock(status_code=code)
        r.json.return_value = body or {}
        r.raise_for_status = (lambda: None) if code < 400 else mock.Mock(side_effect=Exception(code))
        return r

    def get(self, url, params):
        """Pages like the real API can: an empty first page, then one event per page."""
        assert params["privateExtendedProperty"] == "src=myupes"
        pages = [[]] + [[e] for e in self.events.values()]
        i = int(params.get("pageToken") or 0)
        return self._resp(200, {"items": pages[i], **({"nextPageToken": str(i + 1)} if i + 1 < len(pages) else {})})

    def post(self, url, json):
        if json["id"] in self.events or json["id"] in self.deleted:
            return self._resp(409)
        self.events[json["id"]] = json
        return self._resp(200)

    def put(self, url, json):
        self.deleted.discard(json["id"])
        self.events[json["id"]] = json
        return self._resp(200)

    def delete(self, url):
        self.deleted.add(self.events.pop(url.rsplit("/", 1)[1])["id"])
        return self._resp(204)


cal = FakeCal()
with mock.patch.object(sync, "AuthorizedSession", return_value=cal), \
        mock.patch.object(sync.service_account.Credentials, "from_service_account_info"):
    first = sync.sync([A, B], *W)
    assert first.startswith("✅") and "2 upcoming classes" in first and len(cal.events) == 2, first

    assert sync.sync([A, B], *W) is None  # nothing changed -> no message

    moved = sync.sync([A_moved, B], *W)
    assert moved.splitlines() == ["📅 Timetable changed",
                                  "➖ Tue 29 Sep 09:05–10:00 Operating Systems · 11203 · Dr X",
                                  "➕ Tue 29 Sep 14:05–15:00 Operating Systems · 11203 · Dr X"], moved

    back = sync.sync([A, B], *W)  # moved back: its old event id was deleted -> 409 -> restored via PUT
    assert "➕ Tue 29 Sep 09:05" in back and len(cal.events) == 2, back

    assert sync.sync([A, B_new_link], *W) is None  # link-only change: calendar updated, no message
    assert any("teams/new" in e["description"] for e in cal.events.values())

    assert sync.sync([], *W) is None and len(cal.events) == 2  # empty portal answer never wipes the calendar

# --- session handling ---
def jwt(exp):
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
    return f"{enc({'alg': 'HS256'})}.{enc({'exp': int(exp.timestamp())})}.sig"

soon = datetime.now(sync.IST).replace(microsecond=0) + timedelta(hours=20)
assert sync.token_expiry(jwt(soon)) == soon

ok = mock.Mock(status_code=200, json=lambda: [{"x": 1}], raise_for_status=lambda: None)
with mock.patch.object(sync.requests, "post", return_value=ok) as post:
    assert sync.fetch("TOK") == [{"x": 1}]
    h, body = post.call_args.kwargs["headers"], post.call_args.kwargs["json"]
    assert h["Authorization"] == "Bearer TOK" and h["x-studentUniqueId"] == "student-uuid"
    assert body["TimeTableContextDetails"]["StudentCode"] == "student-uuid"
with mock.patch.object(sync.requests, "post", return_value=mock.Mock(status_code=401)):
    assert sync.fetch("TOK") is None
with mock.patch.object(sync.requests, "post", return_value=mock.Mock(status_code=200, json=lambda: [])):
    assert sync.fetch("TOK") is None  # how MyUPES answers a session it no longer accepts

PAST_ONLY = [slot("2020-Aug-04", "10:05 AM", "11:00 AM", "Long past", "Room 1", ["X"])]  # valid answer, nothing upcoming


def run_main(when, token, status=200, slots=PAST_ONLY, calendar=None, env=None):
    """Run sync.py as the workflow would, at `when`; returns (Telegram messages, portal calls, exit code, log)."""
    sent, calls, code, log = [], [], 0, io.StringIO()
    portal = mock.Mock(status_code=status, json=lambda: slots, raise_for_status=lambda: None)
    def post(url, **kw):
        (sent.append(kw["data"]["text"]) if "telegram" in url else calls.append(url))
        return portal
    with mock.patch.dict(os.environ, {**SETUP, "UPES_TOKEN": token, **(env or {})}), \
            mock.patch("requests.post", side_effect=post), \
            mock.patch("datetime.datetime", mock.Mock(wraps=datetime, now=lambda tz=None: when)), \
            mock.patch("google.auth.transport.requests.AuthorizedSession", return_value=calendar or FakeCal()), \
            mock.patch("google.oauth2.service_account.Credentials.from_service_account_info"), \
            contextlib.redirect_stdout(log):
        try:
            runpy.run_path(sync.__file__, run_name="__main__")
        except SystemExit as e:
            code = e.code
    return sent, calls, code, log.getvalue()

day = datetime.now(sync.IST).replace(microsecond=0) + timedelta(days=3)
at8, at14 = day.replace(hour=8, minute=0), day.replace(hour=14, minute=0)
week = jwt(at8 + timedelta(days=5))

sent, calls, code, _ = run_main(at8, week)
assert (sent, len(calls), code) == ([], 1, 0)                          # healthy session, nothing new: silent
assert "🔑" in run_main(at8, week, status=401)[0][0]                  # refused: one reminder with the ~8 am run
assert "🔑" in run_main(at8, week, slots=[])[0][0]                    # empty answer = refused too
assert run_main(at14, week, status=401)[0] == []                       # ...and silence the rest of the day
assert "🔑" in run_main(at14, week, status=401, env={"GITHUB_EVENT_NAME": "workflow_dispatch"})[0][0]  # ...unless run by hand
sent, calls, code, _ = run_main(at8, jwt(at8 - timedelta(hours=1)))
assert "🔑" in sent[0] and calls == [] and code == 0                   # already expired: don't even ask MyUPES
assert "⏳" in run_main(at8, jwt(at8 + timedelta(hours=10)))[0][0]    # ends within 30h: heads-up

bookmark = "javascript:(()=>{const t=(JSON.stringify({...localStorage,...sessionStorage}).match(/eyJ/)||[])[0]})()"
sent, calls, code, _ = run_main(at8, bookmark)
assert "isn't a MyUPES session" in code and calls == [] and sent == [], code  # pasted the wrong thing: clear error

# --- safe for a public repo ---
none_set = {k: "" for k in sync.SECRETS}
sent, calls, code, log = run_main(at8, "", env=none_set)
assert not code and calls == [] and sent == [] and "Not set up yet" in log, (code, log)  # fresh copy: quiet, no failure
sent, calls, code, _ = run_main(at8, week, env={"UPES_STUDENT_ID": "", "TELEGRAM_CHAT_ID": ""})
assert code == "Missing repository secrets: UPES_STUDENT_ID, TELEGRAM_CHAT_ID" and calls == [], code

tomorrow = f"{at8 + timedelta(days=1):%Y-%b-%d}"
future = [slot(tomorrow, "09:05 AM", "10:00 AM", "Secret Subject", "Room 777", ["Prof Hidden"])]
shared = FakeCal()
assert "✅" in run_main(at8, week, slots=future, calendar=shared)[0][0]        # first run fills the calendar
moved_room = [slot(tomorrow, "09:05 AM", "10:00 AM", "Secret Subject", "Room 888", ["Prof Hidden"])]
sent, calls, code, log = run_main(at8, week, slots=moved_room, calendar=shared)  # then a class changes room
assert not code and "Room 888" in sent[0] and "Sent the details to Telegram." in log, (code, sent, log)
assert not any(s in log for s in ("Secret", "Room", "Prof", "student-uuid", "mycal")), log  # counts only

class BrokenCal(FakeCal):
    def get(self, url, params):
        r = requests.Response()
        r.status_code, r.url = 404, url + "?timeMin=x"
        r.request = requests.Request("GET", r.url).prepare()
        return r

sent, calls, code, log = run_main(at8, week, slots=future, calendar=BrokenCal())
assert code == "HTTPError 404 from www.googleapis.com", code      # names the service...
assert "mycal" not in code + log and sent == [], code + log          # ...never the URL holding the calendar id

print("ok")
