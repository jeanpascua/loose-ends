"""Decides what is overdue and which reminder is due. No AI here."""
import datetime as dt
import hashlib
import json

RANK = {"friendly": 1, "firm": 2, "escalate": 3}


def days(later, earlier):
    return (dt.date.fromisoformat(later) - dt.date.fromisoformat(earlier)).days


def judge(item, settings):
    """Return (stage, days late, reason, flags) for one item."""
    today, flags = settings["today"], list(item["problems"])
    if item["status"] != "Open":
        stage = "closed" if item["status"] in ("Received", "Cancelled") else "held"
        return stage, 0, f'Status is {item["status"] or "blank"}', flags
    if not item["due"]:
        flags.append("No due date. Add one before this can be chased.")
        return "no_due", 0, "Open with no due date", flags
    if item["due"] >= today:
        return ("held" if flags else "not_due"), 0, "Not due before today", flags
    late = days(today, item["due"])
    if item["requested"] and item["due"] < item["requested"]:
        flags.append(f'Due {item["due"]}, but only requested on {item["requested"]}. One of these dates is wrong.')
    if item["sent"] and not item["last"]:
        flags.append(f'{item["sent"]} reminders sent, but no date for the last one.')
    if item["last"] and not item["sent"]:
        flags.append("There is a last reminder date, but reminders sent is 0.")
    if item["last"] and item["last"] > today:
        flags.append("The last reminder is dated after today.")
    if flags:
        return "held", late, "Left out of emails. Fix it under Needs a person", flags
    if item["sent"] == 0:
        return "friendly", late, "No reminder sent yet", flags
    gap = days(today, item["last"])
    history = f'{item["sent"]} reminder{"s" if item["sent"] != 1 else ""} sent, last one {f"{gap} day{'s' if gap != 1 else ''} ago" if gap else "today"}'
    left = settings["days_between"] - gap
    if left > 0:
        return "wait", late, f'{history}. Next one in {left} day{"s" if left != 1 else ""}', flags
    if item["sent"] >= settings["before_escalation"]:
        return "escalate", late, history, flags
    return "firm", late, history, flags


def due_soon(items, settings):
    """IDs of open items due from today through the heads-up window. For display only."""
    if not settings.get("heads_up"):
        return []
    last = (dt.date.fromisoformat(settings["today"]) + dt.timedelta(days=settings["heads_up"])).isoformat()
    soon = [i for i in items if i["status"] == "Open" and i["due"] and settings["today"] <= i["due"] <= last]
    return [i["id"] for i in sorted(soon, key=lambda i: (i["due"], i["id"]))]


def plan(items, contacts, settings):
    """Judge every item, then group what needs a reminder now into one email per person."""
    book = {c["name"]: c for c in contacts}
    judged, flags, groups = [], [], {}
    for item in items:
        stage, late, reason, problems = judge(item, settings)
        judged.append({**item, "stage": stage, "late": late, "reason": reason, "flags": problems,
                       "overdue": item["status"] == "Open" and bool(item["due"]) and late > 0})
        for problem in problems:
            fix = "dates" if stage in ("held", "no_due") else None
            flags.append({"item": item["id"], "person": item["person"], "title": item["title"],
                          "text": problem, "fix": fix})
        if stage in RANK:
            groups.setdefault(item["person"], []).append(judged[-1])

    people = []
    for name, group in groups.items():
        # Highest stage first, then the longest overdue.
        group.sort(key=lambda i: (-RANK[i["stage"]], -i["late"], i["id"]))
        top = group[0]
        contact = book.get(name)
        emails = {i["email"] for i in items if i["person"] == name and i["email"]}
        if contact and contact["email"]:
            emails.add(contact["email"])
        person = {"name": name, "org": top["org"], "party": top["party"], "stage": top["stage"],
                  "sender": top["requester"], "items": [i["id"] for i in group],
                  "email": next(iter(emails)) if len(emails) == 1 else "", "cc": None, "blocked": None}

        def flag(message, fix):
            flags.append({"item": None, "person": name, "title": None, "text": message, "fix": fix})

        if not emails:
            person["blocked"] = "No email address. Phone them, or add an address."
            flag(person["blocked"], "email")
        elif len(emails) > 1:
            person["blocked"] = f'Two different email addresses: {", ".join(sorted(emails))}.'
            flag(person["blocked"], "email")
        if not top["requester"]:
            person["blocked"] = "Nobody is listed as the person who asked for this."
            flag(person["blocked"], None)
        if top["stage"] == "escalate":
            if not contact or not contact["esc_name"] or not contact["esc_email"]:
                flag("Ready to escalate, but there is nobody to escalate to. The email goes to them alone.", "escalation")
            elif contact["esc_name"] == top["requester"]:
                flag(f'The escalation contact, {contact["esc_name"]}, is also the sender. Nobody else is copied.', "escalation")
            else:
                person["cc"] = {"name": contact["esc_name"], "email": contact["esc_email"]}
        others = sorted({i["requester"] for i in group} - {top["requester"]})
        if others:
            flag(f'Items were requested by {top["requester"]} and {", ".join(others)}. One email goes out '
                 f'from {top["requester"]}, whose item is furthest along, and marks the others.', None)
        person["others"] = others
        people.append(person)
    people.sort(key=lambda p: (-RANK[p["stage"]], p["name"]))
    return judged, people, flags


def fingerprint(person, items):
    """Changes when any fact behind an email changes, so an old draft cannot be approved."""
    chosen = [i for i in items if i["id"] in person["items"]]
    return hashlib.sha256(json.dumps([person, chosen], sort_keys=True).encode()).hexdigest()[:16]
