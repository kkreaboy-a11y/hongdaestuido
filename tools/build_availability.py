#!/usr/bin/env python3
"""Build stay/availability.json from iCal links.

ICAL_LINKS (GitHub Secret) holds one link per line:
    <unit-id> <ical-url>
A unit may have several lines (Booking, Agoda, Airbnb...). Lines starting with # are ignored.
Unit ids used by the site: u01 ... u09, serene-0f, serene-1f, serene-2f

Only booked nights are written. Guest names, phone digits, reservation links and
the iCal links themselves never leave this script.
"""
import datetime as dt
import json
import os
import re
import sys
import urllib.request

KST = dt.timezone(dt.timedelta(hours=9))
DAYS_AHEAD = 400
OUT = os.environ.get("AVAIL_OUT", "stay/availability.json")


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (availability-sync)"})
    with urllib.request.urlopen(req, timeout=40) as r:
        return r.read().decode("utf-8", "replace")


def unfold(text):
    # RFC 5545 line folding: a line starting with space/tab continues the previous one
    return re.sub(r"\r?\n[ \t]", "", text)


def parse_date(v):
    v = v.strip()
    m = re.match(r"(\d{4})(\d{2})(\d{2})(?:T(\d{2})(\d{2})(\d{2})(Z)?)?$", v)
    if not m:
        return None
    y, mo, d = int(m[1]), int(m[2]), int(m[3])
    if m[4] is None:
        return dt.date(y, mo, d)
    t = dt.datetime(y, mo, d, int(m[4]), int(m[5]), int(m[6]))
    if m[7]:
        t = t.replace(tzinfo=dt.timezone.utc).astimezone(KST)
    return t.date()


def events(text):
    out = []
    for block in re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", unfold(text), re.S):
        props = {}
        for line in block.splitlines():
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            props[k.split(";")[0].upper()] = v
        s = parse_date(props.get("DTSTART", ""))
        e = parse_date(props.get("DTEND", "")) if props.get("DTEND") else None
        if not s:
            continue
        if not e or e <= s:
            e = s + dt.timedelta(days=1)
        out.append((s, e))
    return out


def to_ranges(nights):
    """sorted set of dates -> [[start, end_exclusive], ...]"""
    res = []
    for d in sorted(nights):
        if res and res[-1][1] == d:
            res[-1][1] = d + dt.timedelta(days=1)
        else:
            res.append([d, d + dt.timedelta(days=1)])
    return [[a.isoformat(), b.isoformat()] for a, b in res]


def main():
    raw = os.environ.get("ICAL_LINKS", "")
    links = []
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) == 2:
            links.append((parts[0], parts[1].strip()))
    if not links:
        print("ICAL_LINKS is empty - nothing to do")
        return 0

    today = dt.datetime.now(KST).date()
    horizon = today + dt.timedelta(days=DAYS_AHEAD)
    booked, status = {}, {}
    for i, (unit, url) in enumerate(links, 1):
        nights = booked.setdefault(unit, set())
        try:
            evs = events(fetch(url))
        except Exception as exc:  # keep going; the unit is marked as not fully known
            status[unit] = "error"
            print(f"link {i} ({unit}): fetch failed: {type(exc).__name__}")
            continue
        if status.get(unit) != "error":
            status[unit] = "ok"
        for s, e in evs:
            d = max(s, today)
            while d < e and d < horizon:
                nights.add(d)
                d += dt.timedelta(days=1)
        print(f"link {i} ({unit}): {len(evs)} events")

    # If every link of a unit failed, do not publish it as free: keep the previous data.
    prev = {}
    if os.path.exists(OUT):
        try:
            prev = json.load(open(OUT, encoding="utf-8")).get("units", {})
        except Exception:
            prev = {}
    # A unit with a failed link is not shown as free: keep its last good data, or mark it unknown.
    units, unknown = {}, []
    for unit in booked:
        if status.get(unit) == "error":
            if unit in prev:
                units[unit] = prev[unit]
            else:
                unknown.append(unit)
        else:
            units[unit] = to_ranges(booked[unit])

    data = {
        "updated": dt.datetime.now(KST).replace(microsecond=0).isoformat(),
        "from": today.isoformat(),
        "to": horizon.isoformat(),
        "units": dict(sorted(units.items())),
        "unknown": sorted(unknown),
    }
    os.makedirs(os.path.dirname(OUT) or ".", exist_ok=True)
    new = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    old = open(OUT, encoding="utf-8").read() if os.path.exists(OUT) else ""
    strip = lambda s: re.sub(r'"updated":"[^"]*",', "", s)
    if strip(old) == strip(new):
        print("no change")
        return 0
    open(OUT, "w", encoding="utf-8").write(new)
    print(f"wrote {OUT}: {len(units)} units")
    return 0


if __name__ == "__main__":
    sys.exit(main())
