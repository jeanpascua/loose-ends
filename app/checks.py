"""Checks on everything the AI writes. Plain code: the AI never grades itself."""
import re

from . import dates
from .rules import days

COPIED = re.compile(r"\b(copy|copying|copied|cc|cc'd|cc’d|looping in|escalat\w*)\b", re.I)
DEADLINE = re.compile(
    r"\b(tomorrow|tonight|" + "|".join(dates.WEEKDAYS) +
    r"|end of (?:the )?(?:day|week|month|year)|close of business|within (?:the next )?\w+ (?:hours?|days?|weeks?)"
    r"|(?:this|next) (?:week|month))\b", re.I)
THREAT = re.compile(r"\b(legal action|lawyer|penalt\w+|terminat\w+|breach|withhold\w*|late fee|consequences|sue)\b", re.I)


def flat(text):
    text = text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", text).strip().lower()


def facts_for(item, settings):
    """The only facts an email may use about one item."""
    facts = {"project": item["project"], "item": item["title"], "due_date": dates.long(item["due"]),
             "days_overdue": item["late"], "reminders_already_sent": item["sent"], "stage": item["stage"]}
    if item["last"]:
        facts["last_reminder"] = dates.long(item["last"])
    if item["blocking"]:
        facts["holding_up"] = item["blocking"]
    if item["notes"]:
        facts["our_notes"] = item["notes"]
    return facts


def allowed(items, settings):
    """Dates and numbers that really appear in these items' facts."""
    ok_dates, ok_numbers = set(), {len(items)}
    today = settings["today"]
    y, m, d = map(int, today.split("-"))
    ok_dates.add((y, m, d))
    for item in items:
        for key in ("due", "last"):
            if item[key]:
                ok_dates.add(tuple(map(int, item[key].split("-"))))
                ok_numbers.add(days(today, item[key]))
        ok_numbers |= {item["late"], item["sent"]}
        for text in (item["title"], item["notes"], item["blocking"], item["project"]):
            found, rest = dates.find(text)
            ok_dates |= {(year or int(item["due"][:4]), month, day) for year, month, day in found}
            ok_numbers |= dates.numbers(rest)
    return ok_dates, ok_numbers


def unknown_facts(text, items, settings):
    ok_dates, ok_numbers = allowed(items, settings)
    found, rest = dates.find(text)
    bad = []
    for year, month, day in found:
        if not any((year in (None, y)) and (month, day) == (m, d) for y, m, d in ok_dates):
            bad.append(f"{f'{year}-' if year else ''}{month:02d}-{day:02d}")
    # Sheet codes such as C-201 are part of an item's name, so names come out first.
    low = flat(rest)
    for item in items:
        low = low.replace(flat(item["title"]), " ")
    return bad, sorted(dates.numbers(low) - ok_numbers)


def check_email(subject, body, person, items, settings, everyone):
    """Return a list of {name, ok, detail}. `everyone` is every name in the file."""
    results = []

    def add(name, problems, good):
        results.append({"name": name, "ok": not problems, "detail": "; ".join(problems) or good})

    text = f"{subject}\n{body}"
    low = flat(text)
    lines = [flat(line) for line in body.split("\n")]

    missing, wrong_date = [], []
    item_lines = {}
    for item in items:
        # The opening may name an item too, so the bullet line is the one that counts.
        found = [raw for raw, l in zip(body.split("\n"), lines) if flat(item["title"]) in l]
        line = next((raw for raw in found if raw.lstrip().startswith("-")), found[0] if found else None)
        if line is None:
            missing.append(f'"{item["title"]}" is not in the email')
            continue
        item_lines[item["id"]] = line
        due = tuple(map(int, item["due"].split("-")))
        if not any((y in (None, due[0])) and (m, d) == due[1:] for y, m, d in dates.find(line)[0]):
            wrong_date.append(f'"{item["title"]}" does not give its due date, {dates.long(item["due"])}')
    add("Every item is listed", missing, f'{len(items)} of {len(items)}')
    add("Due dates match the file", wrong_date, f'{len(items)} of {len(items)}')

    invented = []
    bad_dates, bad_numbers = unknown_facts(text, items, settings)
    invented += [f"date {d} is not in the file" for d in bad_dates]
    invented += [f"number {n} is not in the file" for n in bad_numbers]
    for item in items:  # a line about one item may only use that item's own facts
        if item["id"] in item_lines:
            d, n = unknown_facts(item_lines[item["id"]], [item], settings)
            invented += [f'{x} does not belong to "{item["title"]}"' for x in d + n
                         if x not in bad_dates and x not in bad_numbers]
    add("No made-up dates or numbers", invented, "All found in the file")

    known = flat(" ".join([person["name"], person["sender"], person["org"], *person["others"],
                           person["cc"]["name"] if person["cc"] else ""] +
                          [f'{i["title"]} {i["notes"]} {i["project"]} {i["blocking"]}' for i in items]))
    strangers = [n for n in sorted(everyone) if n and flat(n) in low and flat(n) not in known]
    add("Only the right people and projects", [f"{n} does not belong in this email" for n in strangers], "No others named")

    # Item names can contain words like "Tuesday"; look only at the text around them.
    rest = low
    for item in items:
        rest = rest.replace(flat(item["title"]), " ").replace(flat(item["blocking"]) or "\0", " ")
    pushed = sorted({m.group(0) for m in DEADLINE.finditer(rest)})
    add("No made-up deadline or threat",
        [f'"{w}" sets a deadline that is not in the file' for w in pushed] +
        [f'"{m.group(0)}" reads as a threat' for m in THREAT.finditer(rest)], "None found")

    stage, wrong = person["stage"], []
    if stage == "friendly" and COPIED.search(rest):
        wrong.append("A first reminder should not talk about copying or escalating")
    if stage in ("firm", "escalate") and not re.search(r"\b(date|when)\b", rest):
        wrong.append("It should ask for a delivery date")
    if stage == "firm" and COPIED.search(rest):
        wrong.append("Nobody is copied at this stage")
    if stage == "escalate":
        if person["cc"] and flat(person["cc"]["name"]) not in low:
            wrong.append(f'It should say {person["cc"]["name"]} is copied')
        if person["cc"] and not COPIED.search(rest):
            wrong.append(f'It names {person["cc"]["name"]}, but does not say they are copied')
        if not person["cc"] and COPIED.search(rest):
            wrong.append("It says someone is copied, but there is nobody to copy")
        for item in items:
            if item["stage"] == "escalate" and item["blocking"] and flat(item["blocking"]) not in low:
                wrong.append(f'It should say the item is holding up "{item["blocking"]}"')
    add({"friendly": "Fits a friendly first reminder", "firm": "Fits a firm second reminder",
         "escalate": "Fits an escalation"}[stage], wrong, "Wording fits the stage")
    return results


VAGUE = re.compile(r"\b(should|hopefully|hope|try|trying|might|may be|maybe|probably|likely|aim|aiming|if|about|around|"
                   r"think|expect|or so|ish|unless|not|can't|cannot|won't)\b", re.I)
SENT = re.compile(r"\b(sent|send you|attached|attaching|emailed|uploaded|submitted|delivered|shared|dropped off|couriered|went out)\b", re.I)
NOT_SENT = re.compile(r"\b(not|haven't|hasn't|didn't|wasn't|isn't|never|will|once|when|until|before|after|going to|to be)\b", re.I)


PLAIN = {"the", "and", "for", "per", "with", "from", "this", "that", "will", "was", "2nd", "1st"}


def words(text):
    return {w.rstrip("s") for w in re.findall(r"[a-z0-9]{3,}", flat(text).lower())} - PLAIN


def check_update(update, reply, open_items, today, named=None):
    """Return the reasons a person must look closer. An empty list means every check passed.
    open_items maps the id of each item this person still owes to its title. named maps every item
    they were ever asked for, closed ones too, to its project and title."""
    problems = []
    quote = flat(update["quote"])
    if update["item_id"] not in open_items:
        return ["This is not one of this person's open items."]
    if len(quote) < 4 or quote not in flat(reply):
        return ["The quote is not in the reply."]
    if not words(quote) & words(open_items[update["item_id"]]):
        problems.append("The quote does not name this item, so it may be about something else.")
    elif named:
        said = words(quote)
        mine = said & words(named[update["item_id"]])
        rivals = [i for i, name in named.items() if i != update["item_id"] and mine <= said & words(name)]
        if rivals:
            problems.append(f'The quote fits {", ".join(rivals)} just as well, so check which item it is about.')
    if update["kind"] == "promised":
        date, problem = dates.resolve(update["quote"], today)
        if VAGUE.search(quote):
            problems.append(f'"{VAGUE.search(quote).group(0)}" is not a firm promise.')
        if problem:
            problems.append(problem)
        elif date != update["promised_date"]:
            problems.append(f'The AI read {update["promised_date"]}, but the quote says {date}.')
        elif date < today:
            problems.append("The promised date is in the past.")
    elif update["promised_date"]:
        problems.append("A date was given for something that is not a promise.")
    if update["kind"] == "sent" and (not SENT.search(quote) or NOT_SENT.search(quote)):
        problems.append("The quote does not clearly say it was already sent.")
    return problems
