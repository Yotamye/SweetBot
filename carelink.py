"""Extract printed metrics and plotted data from English MiniMed CareLink PDFs."""

import hashlib
import re
from datetime import datetime, timedelta
from io import BytesIO
from statistics import median

import pdfplumber


DATE = r"\d{2}/\d{2}/\d{2,4}"
NUMBER = r"\d+(?:\.\d+)?"
SECTIONS = (
    "Assessment and Progress", "Weekly Review", "Daily Review",
    "Logbook", "Meal Summary", "Sensor & Meter Overview",
)
METRICS = {
    "average": "Average SG",
    "meterAverage": "Average BG",
    "wear": "Sensor Wear",
    "gmi": "GMI",
    "variation": "Coefficient of Variation",
    "insulin": "Total daily dose",
    "basal": "Auto Basal / Basal amount",
    "bolus": "Bolus amount",
    "smartguard": "SmartGuard (per week)",
    "carbs": "Carbs entered / Meal",
}


def parse_date(value):
    parts = value.split("/")
    return datetime.strptime(value, "%d/%m/%Y" if len(parts[-1]) == 4 else "%d/%m/%y").date()


def midpoint(word):
    return (word["x0"] + word["x1"]) / 2


def row(words, y, left=0, right=800, tolerance=1.6):
    return sorted(
        (w for w in words if abs(w["top"] - y) <= tolerance and left <= midpoint(w) < right),
        key=midpoint,
    )


def green(shape):
    color = shape.get("non_stroking_color")
    return isinstance(color, tuple) and len(color) == 3 and color[1] > max(color[0], color[2]) + 0.18


def printed_range(words, shapes, left, right, top, bottom, label_left=None):
    """Read the printed percentage aligned to the green band of a stacked bar."""
    candidates = [
        shape for shape in shapes
        if left <= shape["x0"] < right and top <= shape["top"] < bottom and green(shape)
        and 4 <= shape["width"] <= 48 and shape["height"] > 0.15
    ]
    if not candidates:
        return None
    band = max(candidates, key=lambda shape: shape["height"])
    center = (band["top"] + band["bottom"]) / 2
    values = [
        w for w in words
        if (label_left if label_left is not None else band["x0"] - 2) <= w["x0"] < band["x1"] + 21
        and abs((w["top"] + w["bottom"]) / 2 - center) < 6
        and re.fullmatch(r"\d{1,3}%", w["text"])
    ]
    return int(min(values, key=lambda w: abs((w["top"] + w["bottom"]) / 2 - center))["text"][:-1]) if values else None


def assessment(page, words, dates):
    results = []
    for index, (start, end) in enumerate(zip(dates[::2], dates[1::2])):
        if index > 1:
            break
        item = {"start": start.isoformat(), "end": end.isoformat(), "page": page.page_number}
        for key, label in METRICS.items():
            for word in words:
                if word["x0"] < 430 or not 300 < word["top"] < 555 or word["text"] != label.split()[0] and key != "gmi":
                    continue
                label_text = " ".join(w["text"] for w in row(words, word["top"], 435, 595))
                if not label_text.startswith(label):
                    continue
                bounds = (595, 680) if index == 0 else (680, 770)
                value = " ".join(w["text"] for w in row(words, word["top"], *bounds))
                match = re.match(NUMBER, value)
                if match:
                    item[key] = float(match[0])
                break
        item["inRange"] = printed_range(words, page.rects, 45 + index * 57, 80 + index * 57, 310, 510)
        results.append(item)
    return results


def page_chart(page, words, dates, daily):
    if not dates:
        return []
    panels = []
    for panel in range(2):
        offset = panel * 239.1
        ticks = [
            w for w in words
            if abs(w["top"] - (173.5 if daily else 218.9) - offset) < 3
            and 65 < midpoint(w) < 755 and re.fullmatch(r"[012]\d", w["text"])
        ]
        if len(ticks) < 4:
            continue
        interval = 1 if daily else 3
        hour_width = median(
            (midpoint(b) - midpoint(a)) / interval for a, b in zip(ticks, ticks[1:])
        )
        left = midpoint(ticks[0]) - interval * hour_width
        if not 48 <= left <= 60 or not 6 <= hour_width <= 30:
            continue
        right = left + hour_width * (24 if daily else (96 if panel == 0 else 72))
        start = dates[panel] if daily and panel < len(dates) else dates[0] + timedelta(days=panel * (1 if daily else 4))
        if daily and panel >= len(dates):
            continue
        end = start if daily else min(dates[-1], start + timedelta(days=3 if panel == 0 else 2))
        if start > end:
            continue
        lines = page.lines
        horizontal = [
            line["top"] for line in lines
            if line["width"] > (right - left) * .8 and line["height"] < .05
            and abs(line["x0"] - left) < 2
        ]
        approximate_ys = ((144.37, 165.39) if daily else (172.9, 208.18))
        y180, y70 = [min(horizontal, key=lambda y: abs(y - target - offset), default=0) for target in approximate_ys]
        if abs(y180 - approximate_ys[0] - offset) > 2 or not 18 < y70 - y180 < 38:
            continue
        scale = (y70 - y180) / 110
        from_y, to_y = y180 - 221 * scale, y70 + 21 * scale
        days = {
            (start + timedelta(days=n)).isoformat(): {"segments": [], "events": [], "source": "daily" if daily else "weekly", "page": page.page_number}
            for n in range((end - start).days + 1)
        }

        def coordinate(x, y):
            minute = max(0, round((x - left) * 60 / hour_width))
            day = (start + timedelta(days=minute // 1440)).isoformat()
            return day, minute % 1440, round(180 + (y180 - y) / scale)

        trace = []
        for line in lines:
            if line["stroking_color"] != (0, 0, 0) or abs(line["linewidth"] - .72) > .015:
                continue
            if not left - .6 <= line["x0"] < right or not from_y <= line["top"] <= line["bottom"] <= to_y:
                continue
            # Normal samples are five minutes apart. Accept short, clipped edges at a plot boundary.
            if .08 < line["width"] <= hour_width / 12 + .04:
                trace.append(sorted(line["pts"]))
        previous = None
        for a, b in sorted(trace):
            starts_new = not previous or abs(a[0] - previous[0]) > .04 or abs(a[1] - previous[1]) > .08
            last_day = coordinate(*previous)[0] if previous else None
            for xy in (a, b):
                day, minute, value = coordinate(*xy)
                if day not in days:
                    continue
                segments = days[day]["segments"]
                if starts_new or last_day != day or not segments:
                    segments.append([])
                if not segments[-1] or segments[-1][-1] != [minute, value]:
                    segments[-1].append([minute, value])
                starts_new = False
                last_day = day
            previous = b

        for kind, label, label_y in [
            ("bolus", "Bolus", (224.9 if daily else 283.4) + offset),
            ("carb", "Carbs", (277.4 if daily else 298.9) + offset),
        ]:
            label_word = next((w for w in words if w["text"] == label and w["x0"] < 40 and abs(w["top"] - label_y) < 2), None)
            if label_word is None:
                continue
            for word in row(words, label_word["top"], left - .6, right, tolerance=2.2):
                pattern = r"\d{1,2}" if kind == "carb" else r"\d{1,2}(?:\.\d{1,2})?"
                match = re.fullmatch(rf"({pattern})(?:\((\d+)\))?", word["text"])
                # A compressed weekly label can overlap its neighbor. Skip ambiguous text.
                if not match or not 0 < float(match[1]) <= (99 if kind == "carb" else 25):
                    continue
                day, minute, _ = coordinate(midpoint(word), y180)
                if day in days:
                    days[day]["events"].append([minute, kind, float(match[1]), int(match[2] or 1)])
        if daily:
            item = days[start.isoformat()]
            tdd = next((
                match for w in words if w["text"] == "TDD" and abs(w["top"] - (74.1 + offset)) < 8
                if (match := re.search(rf"TDD ({NUMBER})U", " ".join(v["text"] for v in row(words, w["top"], 210, 270))))
            ), None)
            if tdd:
                item["insulin"] = float(tdd[1])
        panels.extend(days.items())
    return panels


def parse_report(data):
    result = {
        "id": hashlib.sha256(data).hexdigest(), "summaries": [], "days": {}, "sections": {},
        "generated": None, "unit": "mg/dL", "warnings": [],
    }
    bounds = []
    daily_days, weekly_days = {}, {}
    with pdfplumber.open(BytesIO(data)) as document:
        if not 1 <= len(document.pages) <= 90:
            raise ValueError("Choose a CareLink PDF with up to 90 pages.")
        result["pages"] = len(document.pages)
        for page in document.pages:
            # Restrict this parser to verified landscape report geometry.
            if abs(page.width - 792) > 2 or abs(page.height - 612) > 2:
                page.close()
                continue
            words = page.extract_words()
            title = " ".join(w["text"] for w in row(words, 34, 95, 270, 5))
            section = next((name for name in SECTIONS if title.startswith(name)), None)
            if not section:
                page.close()
                continue
            result["sections"].setdefault(section, []).append(page.page_number)
            header = [w for w in words if 40 <= w["top"] <= 62 and 100 < midpoint(w) < 255]
            dates = [parse_date(w["text"].rstrip(",")) for w in header if re.fullmatch(DATE + r",?", w["text"])]
            if section in {"Daily Review", "Weekly Review"}:
                dates.sort()
            if dates:
                bounds.extend(dates[:2] if section == "Assessment and Progress" else dates)
            if not result["generated"]:
                generated = " ".join(w["text"] for w in row(words, 34, 570, 700, 5))
                match = re.search(rf"Generated:\s*({DATE}),?\s*(\d{{1,2}}:\d{{2}})", generated)
                if match:
                    result["generated"] = f"{parse_date(match[1]).isoformat()}T{match[2]}"
            if any(re.search(r"\bmmol/l\b", w["text"], re.IGNORECASE) for w in words):
                result["unit"] = "mmol/L"
            if section == "Assessment and Progress":
                result["summaries"].extend(assessment(page, words, dates))
            elif section in {"Daily Review", "Weekly Review"} and result["unit"] == "mg/dL":
                daily = section == "Daily Review"
                target = daily_days if daily else weekly_days
                for day, panel in page_chart(page, words, dates, daily=daily):
                    if day not in target or (panel["segments"] and not target[day]["segments"]):
                        target[day] = panel
            page.close()
    if not result["sections"] or not bounds:
        raise ValueError("This PDF layout is unsupported. Choose an English CareLink report exported directly from CareLink.")
    result["start"], result["end"] = min(bounds).isoformat(), max(bounds).isoformat()
    result["days"] = {day: {**panel, "events": []} for day, panel in weekly_days.items() if panel["segments"]}
    for day, panel in daily_days.items():
        if panel["segments"] or day not in result["days"]:
            result["days"][day] = panel
        else:
            result["days"][day].update(events=panel["events"], event_page=panel["page"])
    if result["unit"] != "mg/dL":
        result["days"] = {}
        result["warnings"].append("This version supports chart extraction in mg/dL. Printed statistics retain the report’s units.")
    elif not any(day["segments"] for day in result["days"].values()):
        result["warnings"].append("No supported glucose trace was found. Any printed statistics are still available.")
    if not result["summaries"]:
        result["warnings"].append("No Assessment and Progress summary was found.")
    return result
