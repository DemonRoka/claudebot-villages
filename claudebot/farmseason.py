"""The seasons of the field (25.10, eng-sezony; the player: «сезоны» в огороде) — what to sow and when, by the game's own
forecast for the place, as a farmer reads the year: whether a crop sown now ripens before its frost, from which day it
will, when the frost comes to what stands on the beds, and in winter that nothing grows in the field and how long till
the sowing. Facts only: the routine sows and picks by them, the agent and the soul hear them in words.

The game (VSSurvivalMod 1.22, docs/game-facts.md «Огород и сезоны»): a crop takes totalGrowthMonths × days per month
to ripen (BlockEntityFarmland.GetHoursForNextStage), and every 3–4 hours of it a growth step is skipped with the chance
(10 − t) × 0.1 below 10 °C (BlockEntityFastForwardGrowth, config/farming.json), so at 0 °C and below nothing grows. An
hour below the crop's coldDamageBelow marks the unripe crop (its yield × damageGrowthStuntMul, 0.5–0.75, harshWinters)
and 48 such hours kill it; the ripe one is only marked (× coldDamageRipeMul 0.5). Heat above heatDamageAbove the same.
A greenhouse — a closed room under a roof whose ceiling is more glass than not — adds 5 °C.

The forecast: AdminLink's snapshot (admin-players.json `cal`): the temperature at 4:00 and 16:00 of every day of the
year for the spawn (`home`) and for each point of the admin's (`points`, the villages); the nearest to the field is
read (the village «Деревня» lies 4 km north of the spawn and its nights are 5 °C colder).
"""
import math
import os
import re
import time

import ctl

# Crops (game assets 1.22 blocktypes/plant/crop/*.json and plant/pumpkin/motherplant.json, cropProps; where the asset
# says nothing, BlockCropPropertiesType's defaults: cold −5, heat 40): months to ripen, cold damage below, heat damage
# above (°C), growth stages.
CROPS = {"turnip": (0.8, -5, 27, 5), "carrot": (1.03, -10, 32, 7), "soybean": (1.14, -5, 40, 11),
         "cabbage": (1.375, -5, 35, 12), "onion": (1.54, -1, 40, 7), "sunflower": (1.7, -5, 40, 12),
         "pumpkin": (1.7, -5, 40, 8), "parsnip": (1.75, -10, 32, 8), "flax": (1.78, -5, 40, 9),
         "spelt": (1.78, -5, 40, 9), "rye": (1.78, -12, 27, 9), "amaranth": (1.78, 6, 42, 9), "rice": (2.0, 8, 46, 10),
         "peanut": (2.2, 10, 42, 9), "fennel": (2.67, -8, 35, 9), "licorice": (2.67, -8, 35, 9),
         "cassava": (4.4, 4, 44, 9), "pineapple": (5.6, 6, 48, 16)}
RU = {"turnip": "репа", "carrot": "морковь", "soybean": "соя", "cabbage": "капуста", "onion": "лук",
      "sunflower": "подсолнух", "pumpkin": "тыква", "parsnip": "пастернак", "flax": "лён", "spelt": "полба", "rye": "рожь",
      "amaranth": "амарант", "rice": "рис", "peanut": "арахис", "fennel": "фенхель", "licorice": "лакрица",
      "cassava": "кассава", "pineapple": "ананас"}
MONTHS_RU = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября",
             "декабря"]
SEASON_RU = {"spring": "весна", "summer": "лето", "fall": "осень", "winter": "зима"}
SEASONS = ((0.2164, "spring"), (0.4685, "summer"), (0.726, "fall"), (0.9726, "winter"))   # GameCalendar.GetSeason
FULL = 10.0             # delayGrowthBelowTemperature: from here up a crop grows every step
GREENHOUSE = 5.0        # BlockEntityFastForwardGrowth: a greenhouse room's bed is 5 °C warmer
RATE = 0.9              # the soil's growth rate assumed (BlockEntityFarmland.GetGrowthRate: 1 above 50 of its nutrient)
SOW_HOUR = 8            # a day's sowing begins in the morning
HOT_MARKS = 3           # more hot hours than this before ripe: «heat» (the yield marked once)
HOT_KILLS = 36          # the game kills at 48 hot hours (a tenth off for each cooler hour); a margin
COLD_KILLS = 36         # the same for the cold (BlockEntityFarmland: 48 hours below coldDamageBelow kill an unripe crop)
COLD_MARKS = 24         # hours of its frost a sowing may meet on its way and still be worth it («cold»: yield × stunt mul)
SLOW = 2.0              # a sowing that takes more than twice the crop's time lies idle in a cold field: not worth it


def hour_temp(lo, hi, h):
    """The temperature at hour h of a day with its low lo at 4:00 and its high hi at 16:00, a cosine between (as
    ModTemperature turns a day)."""
    h = h % 24
    if 4 <= h <= 16:
        return lo + (hi - lo) * (1 - math.cos(math.pi * (h - 4) / 12.0)) / 2
    return hi - (hi - lo) * (1 - math.cos(math.pi * ((h - 16) % 24) / 12.0)) / 2


def growth(t):
    """The share of growth steps taken at t °C (1 + (t − 10) × 0.1, between 0 and 1)."""
    return max(0.0, min(1.0, 1 + (t - FULL) * 0.1))


class Forecast:
    """A year's forecast for one place: `night`/`day` — the temperature at 4:00 and 16:00 of each day of the year,
    `days` — the world's day now (with its fraction), `dpm` days a month, `name` and `dist` of the place read."""

    def __init__(self, night, day, days, dpm=9, name="", dist=0.0, south=False):
        self.night, self.day, self.days, self.dpm = list(night), list(day), float(days), int(dpm or 9)
        self.name, self.dist, self.south = name, dist, south
        self.n = len(self.night)
        # The cache's key (window): the place's year and the quarter of the day (six game hours, 12 real minutes).
        self.sig = (name, self.n, round(sum(self.night), 1), round(sum(self.day), 1), int(self.days * 4))

    def temp(self, hour):
        """The temperature at the world's hour `hour` (whole hours since the world began)."""
        d = int(hour // 24)
        i = d % self.n
        return hour_temp(self.night[i], self.day[i], hour % 24)

    def now_hour(self):
        return int(self.days * 24)

    def date(self, offset=0.0):
        """«28 марта» — the date `offset` days from now."""
        d = int(math.floor(self.days + offset)) % self.n
        m = min(11, d // self.dpm)
        return "%d %s" % (d - m * self.dpm + 1, MONTHS_RU[m])

    def season(self, offset=0.0):
        frac = ((self.days + offset) % self.n) / float(self.n)
        if self.south:
            frac = (frac + 0.5) % 1.0
        name = "winter"
        for bound, s in SEASONS:
            if frac >= bound:
                name = s
        return name


def forecast(data, pos=None, now=None):
    """The forecast of the place nearest to pos ([x, y, z] or [x, z]; none — the spawn) from AdminLink's snapshot, the
    day moved on by the time since it was written (at most 5 real minutes: a server down stops the calendar), or None."""
    snap = ctl.read_json(os.path.join(data, "admin-players.json")) or {}
    cal = snap.get("cal") or {}
    if cal.get("days") is None:
        return None
    places = [cal.get("home") or {}] + [p for p in cal.get("points") or [] if isinstance(p, dict)]
    places = [p for p in places if p.get("night") and p.get("day") and len(p["night"]) == len(p["day"])]
    if not places:
        return None
    best, dist = places[0], 0.0
    if pos is not None and len(pos) >= 2:
        x, z = float(pos[0]), float(pos[-1])

        def far(p):
            return math.hypot(float(p.get("x", 512000)) - x, float(p.get("z", 512000)) - z)
        best = min(places, key=far)
        dist = far(best)
    days = float(cal["days"])
    try:
        now = time.time() if now is None else now
        ts = float(snap.get("ts") or 0)
        speed, hpd = float(cal.get("speed") or 30), float(cal.get("hpd") or 24)
        if ts and cal.get("run", True) and speed > 0:
            days += min(300.0, max(0.0, now - ts)) * speed / 3600.0 / hpd
    except (TypeError, ValueError):
        pass
    name = best.get("name") or "спавн"
    return Forecast(best["night"], best["day"], days, cal.get("dpm") or 9, name, dist,
                    str(best.get("hemi") or "").lower() == "south")


def props(crop, cold=None, heat=None):
    """(months, cold, heat, stages) of a crop, the farmer's own cold/heat marks over the game's; None if unknown."""
    p = CROPS.get(crop)
    if p is None:
        return None
    return (p[0], p[1] if cold is None else cold, p[2] if heat is None else heat, p[3])


def ripen(fc, crop, start=None, left=1.0, rate=RATE, warm=0.0, cold=None, heat=None, slow=None):
    """Whether `crop` growing from the world's hour `start` (now) with the share `left` of its growth still to go
    ripens unharmed: {"ok": True | "heat" | "cold" (marked by a few hours of heat or of its frost on the way: a smaller
    yield) | False, "why": None | "frost" | "heat" | "year" | "slow", "days": game days
    till ripe (or till it failed), "frost": days till the first hour below its cold (+1 °C) or None}. The hours are
    followed one by one as the game grows a crop (growth), `warm` °C over the forecast (a greenhouse: GREENHOUSE);
    `slow` — more than that many times its time at full speed is «slow» (a seed lying in a cold field)."""
    p = props(crop, cold, heat)
    if p is None or fc is None:
        return None
    months, cold, heat, _ = p
    need = months * fc.dpm * max(0.0, left) / rate          # days of growth at full speed
    limit = fc.n * 24 if not slow else min(fc.n * 24, int(math.ceil(need * slow * 24)))
    h0 = fc.now_hour() if start is None else int(start)
    grown, hot, harm, h = 0.0, 0, 0.0, h0
    chill, chilled, first = 0.0, 0, None
    while grown < need:
        if h - h0 > limit:
            return {"ok": False, "why": "slow" if limit < fc.n * 24 else "year", "days": (h - h0) / 24.0, "frost": None}
        t = fc.temp(h) + warm
        if t < cold + 1:
            # Its frost: the game marks the unripe crop at an hour below its cold (yield × damageGrowthStuntMul) and
            # kills it at 48 such hours, a tenth off for each warmer one. A few marks: «cold» — sown when nothing else
            # ripens clean (03.11 п. 10: rye stands −12 and keeps ¾ of its yield — the players' autumn crop, with
            # turnip that ripens before the cold); more — «frost», not sown.
            if first is None:
                first = (h - h0) / 24.0
            chilled += 1
            chill += 1
            if chill > COLD_KILLS or chilled > COLD_MARKS:
                return {"ok": False, "why": "frost", "days": (h - h0) / 24.0, "frost": first}
        else:
            chill = max(0.0, chill - 0.1)
        # Heat: the game marks the crop (its yield halved, once) and adds up its hot hours, a tenth of an hour off for
        # every cooler one; 48 kill it. A few hot hours: «heat» — it can be sown when nothing else will do.
        if t > heat - 0.5:
            hot += 1
            harm += 1
            if harm > HOT_KILLS:
                return {"ok": False, "why": "heat", "days": (h - h0) / 24.0, "frost": None}
        else:
            harm = max(0.0, harm - 0.1)
        grown += growth(t) / 24.0
        h += 1
    ok = "heat" if hot > HOT_MARKS else "cold" if chilled else True
    return {"ok": ok, "why": None, "days": (h - h0) / 24.0, "frost": first, "hot": hot, "chilled": chilled}


_WINDOWS = {}


def window(fc, crop, rate=RATE, warm=0.0, cold=None, heat=None):
    """The sowing days of `crop` over the coming year: {"first": days from now to the first day a crop sown (in the
    morning) ripens unharmed and in time (SLOW), or None; "last": the last day of that run; "heat": the first day it
    ripens only marked by heat}. Today counts from now. Cached for a quarter of the game day (Forecast.sig)."""
    if fc is None or crop not in CROPS:
        return None
    key = (fc.sig, crop, rate, warm, cold, heat)
    if key in _WINDOWS:
        return _WINDOWS[key]
    if len(_WINDOWS) > 400:
        _WINDOWS.clear()
    first = last = hot = None
    now = fc.now_hour()
    for d in range(fc.n):
        start = now if d == 0 else (now // 24 + d) * 24 + SOW_HOUR
        r = ripen(fc, crop, start, rate=rate, warm=warm, cold=cold, heat=heat, slow=SLOW)
        off = (start - now) / 24.0
        if r["ok"] is True:
            if first is None:
                first = off
            last = off
        elif first is not None:
            break
        elif r["ok"] == "heat" and hot is None:
            hot = off
    out = {"first": first, "last": last, "heat": hot}
    _WINDOWS[key] = out
    return out


def growing_today(fc, warm=0.0):
    """The share of growth a crop takes over the coming 24 hours (0: nothing grows in the field)."""
    h0 = fc.now_hour()
    return sum(growth(fc.temp(h) + warm) for h in range(h0, h0 + 24)) / 24.0


def frost_ahead(fc, below=-1.0, days=None):
    """Days from now to the first hour below `below` °C within `days` (a year), or None."""
    h0 = fc.now_hour()
    for h in range(h0, h0 + int((days or fc.n) * 24)):
        if fc.temp(h) < below:
            return (h - h0) / 24.0
    return None


def frost_due(fc, crop, stage, stages, within=1.0, rate=RATE, warm=0.0, cold=None):
    """A ripe crop on the beds (`stage` of `stages`) the frost of its own (+1 °C over its cold) reaches within `within`
    days: that frost's days from now — picked before it, as its yield would be halved (coldDamageRipeMul); else None.
    An unripe crop is never picked for the frost: the cold only marks it on its way to ripe, or kills it — and a crop
    dead of the cold drops what it would at its stage and its seed at least (BlockEntityDeadCrop.GetDrops: the stored
    crop's drops, a seed added when none is among them), while picked unripe it drops the same without the sure seed
    (25.10 on the stand: six turnips at stage 1 picked gave two seeds). So the frost is left to do it, and the dead crop
    is cleared with the harvest (02.11, «голод как у игрока» п. 10: «мёртвое от холода растение всегда даёт семя»)."""
    p = props(crop, cold)
    if fc is None or p is None:
        return None
    stages = max(2, int(stages or p[3]))
    if float(stage) < stages:
        return None
    return frost_ahead(fc, p[1] + 1 - warm, within)


def growing_report(msg):
    """What grows on the beds by the mod's harvest look («…; turnip x3 growing, stage 3.5 of 5; …»):
    {crop: [beds, mean stage, stages]}, {} where nothing grows, None where the text is no look."""
    if not re.search(r"\d+ beds: \d+ ripe", msg or ""):
        return None
    return {m.group(1): [int(m.group(2)), float(m.group(3)), int(m.group(4))]
            for m in re.finditer(r"([a-z]+) x(\d+) growing, stage ([\d.]+) of (\d+)", msg)}


def frost_picks(fc, growing, within=1.0, warm=0.0):
    """[(crop, days to its frost)] of the crops on the beds ({crop: [beds, stage, stages]}) to be picked before the
    frost now (frost_due)."""
    out = []
    for crop, (n, stage, stages) in sorted((growing or {}).items()):
        if n <= 0:
            continue
        f = frost_due(fc, crop, stage, stages, within=within, warm=warm)
        if f is not None:
            out.append((crop, f))
    return out


def hours_words(d):
    """«через 7 ч» — days as game hours ahead."""
    h = int(round(d * 24))
    return "сейчас" if h <= 0 else "через %d ч" % h


def days_words(d):
    d = int(round(d))
    if d <= 0:
        return "сегодня"
    if d == 1:
        return "завтра"
    tail = "дней" if 11 <= d % 100 <= 14 or d % 10 in (0, 5, 6, 7, 8, 9) else "день" if d % 10 == 1 else "дня"
    return "через %d %s" % (d, tail)


def names(crops):
    return ", ".join(RU.get(c, c) for c in crops)


def field_words(fc, crops=None):
    """The field's season in words, facts only: «Зима (2 марта): в поле не растёт — ночью −19, днём −7; сеять можно
    будет с 3 апреля (через 28 дней): репа, морковь.» `crops` — the seeds there are (else every crop known)."""
    if fc is None:
        return ""
    i = int(fc.days) % fc.n
    lo, hi = fc.night[i], fc.day[i]
    head = "%s (%s)" % (SEASON_RU[fc.season()].capitalize(), fc.date())
    g = growing_today(fc)
    temps = "ночью %+.0f, днём %+.0f" % (lo, hi)
    kinds = [c for c in (crops or CROPS) if c in CROPS]
    wins = {c: window(fc, c) for c in kinds}
    now = [c for c in kinds if wins[c]["first"] == 0]
    if g < 0.05:
        out = "%s: в поле не растёт — %s" % (head, temps)
    elif g < 0.5:
        out = "%s: в поле растёт медленно — %s" % (head, temps)
    else:
        out = "%s: в поле растёт — %s" % (head, temps)
    if now:
        lasts = sorted(now, key=lambda c: wins[c]["last"])
        out += "; посеянное сегодня вызреет до мороза и жары: %s (сеять: %s)" % (
            names(now), ", ".join("%s — до %s" % (RU.get(c, c), fc.date(wins[c]["last"])) for c in lasts[:3]))
    else:
        soon = sorted((wins[c]["first"], c) for c in kinds if wins[c]["first"] is not None)
        if soon:
            d0 = soon[0][0]
            first = [c for d, c in soon if d - d0 < 1]
            out += "; сеять можно будет с %s (%s): %s" % (fc.date(d0), days_words(d0), names(first))
        elif kinds:
            out += "; в этом году в поле ни одна не вызреет без потерь: %s" % names(kinds)
    if g >= 0.05:
        f = frost_ahead(fc, -1.0, 30)
        if f is not None:
            out += "; мороз ниже −1 — %s (%s)" % (fc.date(f), days_words(f))
    return out + "."


def winter_idle(fc, crops=None, soon=2.0):
    """Nothing grows in the field today and no crop's sowing opens within `soon` days: a winter's field (no weeding, no
    looking at bare beds). False without a forecast."""
    if fc is None or growing_today(fc) >= 0.05:
        return False
    for c in (crops or CROPS):
        w = window(fc, c)
        if w and w["first"] is not None and w["first"] <= soon:
            return False
    return True
