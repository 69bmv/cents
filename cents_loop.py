#!/usr/bin/env python3
"""
CEnT-S watcher for GitHub Actions (free).
Each run loops for up to ~5h40m, checking every minute between START_HOUR and
END_HOUR (Cairo time). Telegram message ONLY when a session becomes bookable.
"""
import json
import os
import subprocess
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHAT_ID = os.environ["CHAT_ID"]
TEST_MODE = os.environ.get("MODE") == "test"

TIMEZONE = "Africa/Cairo"
START_HOUR = 9
END_HOUR = 18
CHECK_EVERY_SECONDS = 60
MAX_RUN_SECONDS = 5 * 3600 + 40 * 60  # stay under GitHub's 6h job limit

URL = "https://testcisia.it/calendario.php?tolc=cents&l=gb&lingua=inglese"
BOOKING_URL = "https://testcisia.it/studenti_tolc/login_sso.php"
SEEN_FILE = "seen.json"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; personal-watcher)"}
TZ = ZoneInfo(TIMEZONE)


def send_telegram(text):
    r = requests.post(
        f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
        data={"chat_id": CHAT_ID, "text": text, "disable_web_page_preview": True},
        timeout=20,
    )
    r.raise_for_status()


def parse_date(s):
    try:
        return datetime.strptime(s.strip(), "%d/%m/%Y").date()
    except ValueError:
        return None


def fetch_rows():
    html = requests.get(URL, headers=HEADERS, timeout=30).text
    soup = BeautifulSoup(html, "html.parser")
    rows = []
    for tr in soup.select("table tr"):
        c = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
        if len(c) < 8:
            continue
        rows.append(
            dict(format=c[0], university=c[1], region=c[2], city=c[3],
                 deadline=c[4], seats=c[5], state=c[6], date=c[7])
        )
    return rows


def is_bookable(r):
    if "NOT LONGER AVAILABLE" in r["state"].upper():
        return False
    d = parse_date(r["deadline"])
    if d and d < datetime.now(TZ).date():
        return False
    return True


def key(r):
    return f'{r["format"]}|{r["university"]}|{r["city"]}|{r["date"]}'


def load_seen():
    if os.path.exists(SEEN_FILE):
        with open(SEEN_FILE) as f:
            return set(json.load(f))
    return set()


def persist(seen):
    """Save state and push it to the repo so the next run remembers it."""
    with open(SEEN_FILE, "w") as f:
        json.dump(sorted(seen), f)
    cmds = [
        ["git", "config", "user.name", "bot"],
        ["git", "config", "user.email", "bot@users.noreply.github.com"],
        ["git", "add", SEEN_FILE],
        ["git", "commit", "-m", "update state"],
        ["git", "pull", "--rebase"],
        ["git", "push"],
    ]
    for c in cmds:
        subprocess.run(c, check=False, capture_output=True)


def check_once(seen):
    rows = fetch_rows()
    if not rows:
        raise RuntimeError("No table found - page layout may have changed")
    open_now = {key(r): r for r in rows if is_bookable(r)}
    old = set(seen)
    seen &= set(open_now)  # forget closed ones so a re-opening alerts again
    for k, r in open_now.items():
        if k in seen:
            continue
        send_telegram(
            "🚨 CEnT-S date available!\n\n"
            f'{r["format"]} - {r["university"]}\n'
            f'City: {r["city"]} ({r["region"]})\n'
            f'Test date: {r["date"]}\n'
            f'Book before: {r["deadline"]}\n'
            f'Seats: {r["seats"]} | State: {r["state"]}\n\n'
            f"Book now: {BOOKING_URL}"
        )
        seen.add(k)
        print("Notified:", k, flush=True)
    if seen != old:
        persist(seen)
    return len(open_now), len(rows)


def main():
    seen = load_seen()

    if TEST_MODE:
        n_open, n_rows = check_once(seen)
        send_telegram(
            f"✅ Test OK. The page has {n_rows} sessions, {n_open} bookable right now."
        )
        return

    start = time.time()
    failures = 0
    warned = False
    while time.time() - start < MAX_RUN_SECONDS:
        now = datetime.now(TZ)
        if now.hour >= END_HOUR:
            break
        if now.hour < START_HOUR:
            time.sleep(30)
            continue
        try:
            n_open, n_rows = check_once(seen)
            print(now.strftime("%H:%M:%S"), "ok, open:", n_open, flush=True)
            failures = 0
            warned = False
        except Exception as e:
            failures += 1
            print("Error:", e, flush=True)
            if failures >= 15 and not warned:
                try:
                    send_telegram(f"⚠️ Watcher failed {failures} checks in a row: {e}")
                    warned = True
                except Exception:
                    pass
        time.sleep(CHECK_EVERY_SECONDS)


if __name__ == "__main__":
    main()
