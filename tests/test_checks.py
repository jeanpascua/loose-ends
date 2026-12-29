"""Break a good email in many ways. Each break must be caught by the named check."""
import pytest

from app import checks, dates, rules


def good(register, name):
    items, contacts, settings = register
    judged, people, _ = rules.plan(items, contacts, settings)
    person = next(p for p in people if p["name"] == name)
    mine = [next(i for i in judged if i["id"] == x) for x in person["items"]]
    everyone = {c["name"] for c in contacts} | {i["requester"] for i in items} | {i["project"] for i in items}
    lines = "\n".join(f'- {i["project"]}: {i["title"]} was due {dates.long(i["due"])}'
                      + (f' and is holding up {i["blocking"]}.' if i["stage"] == "escalate" and i["blocking"] else ".") for i in mine)
    opening = f'I am copying {person["cc"]["name"]}.' if person["cc"] else "These items are still open."
    body = f'Hi {name.split()[0]},\n\n{opening}\n\n{lines}\n\nWhat date will you deliver them?\n\n{person["sender"]}'
    return body, lambda text: [r["name"] for r in checks.check_email("Open items", text, person, mine, settings, everyone)
                               if not r["ok"]]


@pytest.mark.parametrize("name", ["Avery Stone", "Omar Haddad", "Sofia Marchetti", "Colette Baird", "Daniel Cho"])
def test_good_email_passes(register, name):
    body, failed = good(register, name)
    assert failed(body) == []


@pytest.mark.parametrize("old, new, check", [
    ("Servicing brief update", "The brief", "Every item is listed"),
    ("December 15, 2026", "December 16, 2026", "Due dates match the file"),
    ("December 15, 2026", "December 7, 2026", "Due dates match the file"),
    ("What date", "We asked 9 times. What date", "No made-up dates or numbers"),
    ("What date", "We need them January 4, 2027. What date", "No made-up dates or numbers"),
    ("What date", "We need them by Friday. What date", "No made-up deadline or threat"),
    ("What date", "We need them within two days. What date", "No made-up deadline or threat"),
    ("What date", "We may take legal action. What date", "No made-up deadline or threat"),
    ("What date", "Tara Nguyen is waiting. What date", "Only the right people and projects"),
    ("What date", "Project Elm is late too. What date", "Only the right people and projects"),
    ("Renee Okafor", "your manager", "Fits an escalation"),
    ("Site plan resubmission", "the job", "Fits an escalation"),
    ("What date will you deliver them?", "Please send them.", "Fits an escalation"),
])
def test_broken_escalation_is_caught(register, old, new, check):
    body, failed = good(register, "Avery Stone")
    assert old in body
    assert check in failed(body.replace(old, new))


def test_wrong_tone_is_caught(register):
    body, failed = good(register, "Sofia Marchetti")
    assert failed(body.replace("These items", "I am copying your manager. These items")) == ["Fits a firm second reminder"]
    body, failed = good(register, "Omar Haddad")
    assert failed(body.replace("These items", "I am copying your manager. These items")) == ["Fits an escalation"]


OPEN = {"OI-001": "Grading plan, study and brief"}
REPLY = "The plan was sent yesterday. The study will come Thursday. The brief should be ready January 5. Not sent: the memo."


@pytest.mark.parametrize("kind, date, quote, ok", [
    ("sent", None, "The plan was sent yesterday", True),
    ("promised", "2026-12-31", "The study will come Thursday", True),
    ("promised", "2027-01-01", "The study will come Thursday", False),
    ("promised", "2027-01-05", "The brief should be ready January 5", False),
    ("sent", None, "Not sent: the memo", False),
    ("sent", None, "I sent everything", False),
    ("no_date", None, "The brief should be ready January 5", True),
])
def test_reply_updates(kind, date, quote, ok):
    update = {"item_id": "OI-001", "kind": kind, "promised_date": date, "quote": quote}
    assert (checks.check_update(update, REPLY, OPEN, "2026-12-29") == []) is ok


def test_reply_about_another_item_is_stopped():
    """Seen in use: a finished item's news was pinned on the one item still open."""
    reply = "The groundwater addendum is not finished."
    update = {"item_id": "OI-006", "kind": "no_date", "promised_date": None, "quote": reply}
    assert checks.check_update(update, reply, {"OI-006": "Proposal for test pit program"}, "2026-12-29")


def test_reply_cannot_touch_someone_elses_item():
    update = {"item_id": "OI-009", "kind": "sent", "promised_date": None, "quote": "The plan was sent yesterday"}
    assert checks.check_update(update, REPLY, OPEN, "2026-12-29")


@pytest.mark.parametrize("text, expected", [
    ("tomorrow", "2026-12-30"), ("on Tuesday", "2027-01-05"), ("Jan 8", "2027-01-08"), ("8 January 2027", "2027-01-08"),
    ("next Friday", None), ("February 30", None), ("Monday or Wednesday", None), ("soon", None),
])
def test_reply_dates(text, expected):
    assert dates.resolve(text, "2026-12-29")[0] == expected


def test_copied_person_must_be_said_to_be_copied(register):
    body, failed = good(register, "Avery Stone")
    assert failed(body.replace("I am copying Renee Okafor.", "Renee Okafor knows.")) == ["Fits an escalation"]


@pytest.mark.parametrize("quote, ok", [
    ("The groundwater report was sent", True),
    ("The groundwater one was sent", False),
    ("The groundwater addendum was sent", False),
])
def test_quote_that_fits_two_items_goes_to_a_person(quote, ok):
    named = {"A": "Project Elm Groundwater report", "B": "Project Elm Groundwater addendum"}
    update = {"item_id": "A", "kind": "sent", "promised_date": None, "quote": quote}
    assert (checks.check_update(update, quote, {"A": "Groundwater report"}, "2026-12-29", named) == []) is ok
