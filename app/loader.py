"""Reads the Excel file. Keeps bad cells as problems instead of guessing or stopping."""
import datetime as dt
import io

import openpyxl

ITEM_COLUMNS = {
    "Item ID": "id", "Project": "project", "Item": "title", "Type": "type",
    "Owed by": "person", "Organisation": "org", "Party type": "party",
    "Email": "email", "Requested by": "requester", "Date requested": "requested",
    "Date due": "due", "Status": "status", "Date received": "received",
    "Reminders sent": "sent", "Last reminder": "last", "Priority": "priority",
    "Blocking": "blocking", "Notes": "notes",
}
CONTACT_COLUMNS = {
    "Name": "name", "Organisation": "org", "Party type": "party", "Email": "email",
    "Escalation contact": "esc_name", "Escalation email": "esc_email",
}
DATES = ("requested", "due", "received", "last")
STATUSES = ("Open", "Received", "Cancelled")


class BadFile(Exception):
    """The file cannot be used. The message says what to fix."""


def text(value):
    return "" if value is None else str(value).strip()


def to_date(value):
    """Return (ISO date or None, problem or None)."""
    if value is None or text(value) == "":
        return None, None
    if isinstance(value, dt.datetime):
        return value.date().isoformat(), None
    if isinstance(value, dt.date):
        return value.isoformat(), None
    try:
        return dt.date.fromisoformat(text(value)[:10]).isoformat(), None
    except ValueError:
        return None, f'"{text(value)}" is not a date the tool can read'


def rows(wb, sheet, columns):
    if sheet not in wb.sheetnames:
        raise BadFile(f'The file has no "{sheet}" tab.')
    data = list(wb[sheet].iter_rows(values_only=True))
    header = [text(c) for c in data[0]] if data else []
    missing = [c for c in columns if c not in header]
    if missing:
        raise BadFile(f'The "{sheet}" tab is missing these columns: {", ".join(missing)}.')
    twice = [c for c in columns if header.count(c) > 1]
    if twice:
        raise BadFile(f'The "{sheet}" tab has more than one column named {", ".join(twice)}. Keep one of each.')
    for number, row in enumerate(data[1:], start=2):
        if any(text(c) for c in row):
            yield number, {key: row[header.index(name)] for name, key in columns.items()}


def load(content: bytes):
    try:
        wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
    except Exception as error:
        raise BadFile("This is not an Excel file the tool can open (.xlsx).") from error

    items, seen = [], set()
    for number, raw in rows(wb, "Register", ITEM_COLUMNS):
        item = {"row": number, "problems": []}
        for key, value in raw.items():
            if key in DATES:
                item[key], problem = to_date(value)
                if problem:
                    item["problems"].append(problem)
            elif key == "sent":
                try:
                    item["sent"] = int(value or 0)
                except (TypeError, ValueError):
                    item["sent"] = 0
                    item["problems"].append(f'Reminders sent is "{text(value)}", not a number')
            else:
                item[key] = text(value)
        if not item["id"]:
            item["id"] = f"Row {number}"
            item["problems"].append("No item ID")
        if item["id"] in seen:
            item["problems"].append(f'Item ID {item["id"]} is used more than once')
            item["id"] = f'{item["id"]} (row {number})'
        seen.add(item["id"])
        if item["status"] not in STATUSES:
            item["problems"].append(f'Status "{item["status"]}" is not one the tool knows')
        items.append(item)

    contacts = []
    for _, raw in rows(wb, "Contacts", CONTACT_COLUMNS):
        contact = {key: text(value) for key, value in raw.items()}
        if any(c["name"] == contact["name"] and c != contact for c in contacts):
            raise BadFile(f'The "Contacts" tab lists {contact["name"] or "a blank name"} twice with different details. Keep one row.')
        contacts.append(contact)

    if "Settings" not in wb.sheetnames:
        raise BadFile('The file has no "Settings" tab.')
    found = {text(r[0]): r[1] for r in wb["Settings"].iter_rows(values_only=True) if r and len(r) > 1}
    today, problem = to_date(found.get("Today"))
    if not today:
        raise BadFile(f'The Settings tab needs a "Today" date. {problem or ""}'.strip())
    try:
        settings = {
            "today": today,
            "days_between": int(found["Days between reminders"]),
            "before_escalation": int(found["Reminders before escalation"]),
        }
    except (KeyError, TypeError, ValueError) as error:
        raise BadFile('The Settings tab needs numbers for "Days between reminders" and '
                      '"Reminders before escalation".') from error
    if settings["days_between"] < 1 or settings["before_escalation"] < 1:
        raise BadFile('"Days between reminders" and "Reminders before escalation" must be 1 or more.')
    heads_up = found.get("Heads-up window (days)")  # optional: without it, the screen shows no "Due in the next" list
    if isinstance(heads_up, (int, float)) and not isinstance(heads_up, bool) and 1 <= heads_up <= 365:
        settings["heads_up"] = int(heads_up)
    return items, contacts, settings


def save_copy(original: bytes, items, contacts) -> bytes:
    """Write the current state into a copy of the original file. Other cells stay as they were."""
    wb = openpyxl.load_workbook(io.BytesIO(original))
    ws = wb["Register"]
    header = {text(c.value): c.column for c in ws[1]}
    for item in items:
        for name, key in ITEM_COLUMNS.items():
            if key not in ("status", "received", "sent", "last", "notes", "due", "requested", "email"):
                continue
            cell = ws.cell(row=item["row"], column=header[name])
            value = item[key]
            if key in DATES:
                old, problem = to_date(cell.value)
                if problem and value is None:
                    continue  # keep the unreadable original so a person can see it
                if old == value:
                    continue
                cell.value = dt.datetime.fromisoformat(value) if value else None
                cell.number_format = "yyyy-mm-dd"
            elif key == "sent":
                if cell.value != value and not any("Reminders sent" in p for p in item["problems"]):
                    cell.value = value
            elif text(cell.value) != value:
                cell.value = value or None
                if value:
                    cell.data_type = "s"  # never let a note turn into a formula
    ws = wb["Contacts"]
    header = {text(c.value): c.column for c in ws[1]}
    known = {c["name"]: c for c in contacts}
    for row in range(2, ws.max_row + 1):
        contact = known.get(text(ws.cell(row=row, column=header["Name"]).value))
        if contact:
            for name in ("Email", "Escalation contact", "Escalation email"):
                cell = ws.cell(row=row, column=header[name])
                value = contact[CONTACT_COLUMNS[name]]
                if text(cell.value) != value:
                    cell.value = value or None
                    if value:
                        cell.data_type = "s"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
