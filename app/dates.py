"""Finds dates and numbers in plain text, so code can check what the AI wrote."""
import datetime as dt
import re

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTH = (r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
         r"sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?")
PATTERNS = [
    (re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"), ("y", "m", "d")),
    (re.compile(rf"\b{MONTH}\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(\d{{4}})\b)?", re.I), ("m", "d", "y")),
    (re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{MONTH}(?:,?\s+(\d{{4}})\b)?", re.I), ("d", "m", "y")),
]
WORDS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen".split())}


def long(iso):
    d = dt.date.fromisoformat(iso)
    return f"{d:%B} {d.day}, {d.year}"


def find(text):
    """Return ([(year or None, month, day)], the text with those dates blanked out)."""
    found = []
    for pattern, order in PATTERNS:
        def take(match):
            part = dict(zip(order, match.groups()))
            month = part["m"]
            month = int(month) if month.isdigit() else MONTHS[month[:3].lower()]
            found.append((int(part["y"]) if part["y"] else None, month, int(part["d"])))
            return " " * len(match.group())
        text = pattern.sub(take, text)
    return found, text


def numbers(text):
    """Digits and spelled-out numbers from two up ("one" is too common to mean a count)."""
    found = {int(n) for n in re.findall(r"\d+", text)}
    return found | {n for w, n in WORDS.items() if n > 1 and re.search(rf"\b{w}\b", text, re.I)}


def resolve(text, today):
    """Work out the single future date a phrase points to. Return (ISO date or None, problem)."""
    now, options = dt.date.fromisoformat(today), set()
    found, rest = find(text)
    for year, month, day in found:
        try:
            date = dt.date(year or now.year, month, day)
            if not year and (now - date).days > 180:
                date = dt.date(now.year + 1, month, day)  # "Jan 8", said in December
        except ValueError:
            return None, "The date in the quote does not exist."
        options.add(date)
    if not found:
        low = rest.lower()
        if re.search(r"\btomorrow\b", low):
            options.add(now + dt.timedelta(days=1))
        for number, name in enumerate(WEEKDAYS):
            if re.search(rf"\bnext\s+{name}\b", low):
                return None, f'"Next {name.title()}" can mean two different dates.'
            if re.search(rf"\b{name}\b", low):
                options.add(now + dt.timedelta(days=(number - now.weekday() - 1) % 7 + 1))
    if not options:
        return None, "The quote has no exact date."
    if len(options) > 1:
        return None, "The quote has more than one date."
    return options.pop().isoformat(), None
