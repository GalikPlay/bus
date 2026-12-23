"""Збирає розклад автобусів Тернопіль <-> Ігровиця з ticket.bus.com.ua у schedule.json.

Запускається роботом GitHub Actions (.github/workflows/update.yml) кілька разів на день.
Сирі сторінки зберігаються в debug/, щоб можна було перевірити, що саме прийшло.
"""
import json, os, re, sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

KYIV = ZoneInfo("Europe/Kyiv")
CITY, VILLAGE = "UA6110100000", "UA6125283401"   # Тернопіль, Ігровиця
DAYS = 7
URL = "https://ticket.bus.com.ua/order/forming_bn"
HEAD = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
                      "(KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1",
        "Accept-Language": "uk-UA,uk;q=0.9"}

TIME = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
BLOCK = re.compile(r"(\d\d\.\d\d\.\d\d)\s+(\d{6})\s+(\d{6})\s+(\d{6})")
NUMS = re.compile(r"(\d+(?:[.,]\d+)?)\s*\|\s*(\d+)\s*\|\s*(\d{1,3})\s*%")
ROUTE = re.compile(r"^([0-9A-Za-zА-ЯІЇЄҐа-яіїєґ/#]{2,12})\s+(.+?\s[-–]\s.+)$")


def nice(s):
    """ТЕРНОПІЛЬ АВ - МИЛЬНЕ -> Тернопіль АВ – Мильне"""
    out = []
    for w in re.split(r"(\s+|-|/)", s.strip().rstrip("#")):
        if w.isupper() and len(w) > 3 and "." not in w and w not in ("ПРАТ",):
            w = w[:1] + w[1:].lower()
        out.append(w)
    return re.sub(r"\s-\s", " – ", "".join(out))


def fetch(src, dst, day, tag):
    p = {"point_from": src, "point_to": dst, "date": day.strftime("%d.%m.%y"), "date_add": "1",
         "fn": "round_search", "lang": "ua", "count": "1", "p": "1", "email": ""}
    r = requests.get(URL, params=p, headers=HEAD, timeout=40)
    r.raise_for_status()
    os.makedirs("debug", exist_ok=True)
    with open(f"debug/{tag}-{day:%Y%m%d}.html", "wb") as f:
        f.write(r.content)
    return r.content


def parse(html, dest_word):
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["script", "style", "noscript"]):
        t.decompose()
    lines = [re.sub(r"\s+", " ", x).strip() for x in soup.get_text("\n").split("\n")]
    text = "\n".join(x for x in lines if x)
    starts = list(BLOCK.finditer(text))
    trips = []
    for i, m in enumerate(starts):
        chunk = text[m.end(): starts[i + 1].start() if i + 1 < len(starts) else len(text)]
        d = datetime.strptime(m.group(1), "%d.%m.%y").date()
        times = TIME.findall(chunk)
        if len(times) < 2:
            continue
        flat = chunk.replace("·", "|").replace("\n", " | ")
        dep = "%02d:%s" % (int(times[0][0]), times[0][1])
        # arrival = first time followed by the destination name; otherwise the second time
        am = re.search(r"([01]?\d|2[0-3]):([0-5]\d)\s*\|?\s*" + dest_word, flat, re.I)
        arr = "%02d:%s" % ((int(am.group(1)), am.group(2)) if am else (int(times[1][0]), times[1][1]))
        nm = NUMS.search(flat)
        price = float(nm.group(1).replace(",", ".")) if nm else None
        dist = int(nm.group(2)) if nm else None
        rel = int(nm.group(3)) if nm else None
        tail = chunk[chunk.find("%") + 1:] if "%" in chunk else chunk
        tl = [x.strip(" ·|-") for x in tail.split("\n")]
        tl = [x for x in tl if x and not re.fullmatch(r"[-–\d%\s]+", x)]
        route = name = carrier = bus = ""
        seats = None
        for j, x in enumerate(tl):
            rm = ROUTE.match(x)
            if rm:
                route, name = rm.group(1), rm.group(2)
                rest = tl[j + 1: j + 3]
                if rest:
                    carrier = rest[0]
                if len(rest) > 1:
                    bus = rest[1]
                break
        if not route:  # single-line layout: "2059П3 ТЕРНОПІЛЬ АВ - МИЛЬНЕ ЗАГОРОДНИЙ В.П. ..."
            rm = re.search(r"([0-9]{2,6}[A-Za-zА-ЯІЇЄҐ0-9]{0,4})\s+([А-ЯІЇЄҐ0-9 ().,'’-]+?\s-\s[А-ЯІЇЄҐ0-9 ().'’/-]+?)(?=\s[А-ЯІЇЄҐ][А-ЯІЇЄҐ'’-]+\s[А-ЯІЇЄҐ]\.|\s*$)", flat)
            if rm:
                route, name = rm.group(1), rm.group(2)
        sm = re.search(r"(\d{1,3})\s*$", bus)
        if sm:
            seats = int(sm.group(1))
            bus = bus[: sm.start()].strip()
        name = nice(name) if name else ""
        dest = name.split("–")[-1].strip() if "–" in name else ""
        dest = dest.split("/")[0].strip() or dest   # "Мшанець/Збор/" -> "Мшанець"
        trips.append({"date": d.isoformat(), "dep": dep, "arr": arr, "price": price, "route": route,
                      "dest": dest, "name": name, "carrier": nice(carrier) if carrier.isupper() else carrier,
                      "bus": nice(bus) if bus.isupper() else bus, "seats": seats, "rel": rel, "dist": dist})
    return trips


def collect(src, dst, dest_word, tag):
    today = datetime.now(KYIV).date()
    seen, out = set(), []
    for k in range(0, DAYS, 2):          # date_add=1 also returns the next day
        day = today + timedelta(days=k)
        try:
            html = fetch(src, dst, day, tag)
        except Exception as e:
            print(f"[{tag}] {day}: помилка запиту: {e}")
            continue
        got = parse(html, dest_word)
        print(f"[{tag}] {day}: знайдено {len(got)} рейсів")
        for t in got:
            key = (t["date"], t["dep"], t["route"])
            if key not in seen and t["date"] >= today.isoformat():
                seen.add(key)
                out.append(t)
    out.sort(key=lambda t: (t["date"], t["dep"]))
    return out


def main():
    old = {}
    if os.path.exists("schedule.json"):
        with open("schedule.json", encoding="utf-8") as f:
            old = json.load(f)
    to = collect(CITY, VILLAGE, "ІГРОВИЦ", "to")
    back = collect(VILLAGE, CITY, "ТЕРНОП", "from")
    if not to and not back:
        print("Нічого не знайдено: залишаю старий розклад. Подивись файли в debug/.")
        sys.exit(1)
    data = {"updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "source": "https://ticket.bus.com.ua", "places": {"city": "Тернопіль", "village": "Ігровиця"},
            "dirs": {"to": to or old.get("dirs", {}).get("to", []),
                     "from": back or old.get("dirs", {}).get("from", [])}}
    with open("schedule.json", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print(f"Готово: в Ігровицю {len(data['dirs']['to'])}, в Тернопіль {len(data['dirs']['from'])}")


if __name__ == "__main__":
    main()
