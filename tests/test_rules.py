from app import rules


def find(rows, key, value):
    return next(r for r in rows if r[key] == value)


def test_sample_totals(register):
    judged, people, _ = rules.plan(*register)
    assert sum(i["overdue"] for i in judged) == 24
    assert len({i["person"] for i in judged if i["overdue"]}) == 17
    assert sorted(i["id"] for i in judged if i["stage"] == "wait") == ["OI-006", "OI-017", "OI-027", "OI-037"]
    assert len([p for p in people if not p["blocked"]]) == 13


def test_one_person_with_items_at_three_stages_gets_one_email(register):
    _, people, _ = rules.plan(*register)
    avery = find(people, "name", "Avery Stone")
    assert (avery["stage"], avery["sender"], avery["cc"]["name"]) == ("escalate", "Dana Kessler", "Renee Okafor")
    assert avery["items"] == ["OI-001", "OI-002", "OI-003", "OI-004"]
    assert avery["others"] == ["Reid Calloway"]


def test_nobody_to_escalate_to_is_flagged(register):
    _, people, flags = rules.plan(*register)
    for name in ("Omar Haddad", "Wesley Tan"):
        assert find(people, "name", name)["cc"] is None
        assert any(f["person"] == name and f["fix"] == "escalation" for f in flags)


def test_problems_in_the_file_are_held_not_guessed(register):
    judged, people, flags = rules.plan(*register)
    assert find(judged, "id", "OI-020")["stage"] == "no_due"
    assert find(judged, "id", "OI-032")["stage"] == "held"
    assert "OI-032" not in find(people, "name", "Bianca Rossi")["items"]
    assert "Phone them" in find(people, "name", "Felix Arsenault")["blocked"]
    assert {"OI-020", "OI-032"} <= {f["item"] for f in flags}


def test_due_today_is_not_overdue(register):
    judged, _, _ = rules.plan(*register)
    assert not find(judged, "id", "OI-008")["overdue"]


def test_changing_days_between_reminders_changes_who_waits(register):
    items, contacts, settings = register
    before = {i["id"] for i in rules.plan(items, contacts, settings)[0] if i["stage"] == "wait"}
    after = {i["id"] for i in rules.plan(items, contacts, {**settings, "days_between": 10})[0] if i["stage"] == "wait"}
    assert before < after


def test_reminder_is_allowed_on_exactly_the_last_waiting_day(register):
    _, _, settings = register
    item = {"status": "Open", "due": "2026-12-01", "requested": "2026-11-01", "sent": 1, "problems": []}
    assert rules.judge({**item, "last": "2026-12-22"}, settings)[0] == "firm"
    assert rules.judge({**item, "last": "2026-12-23"}, settings)[0] == "wait"


def test_due_soon_lists_open_items_inside_the_heads_up_window(register):
    items, contacts, settings = register
    assert settings["heads_up"] == 3
    assert rules.due_soon(items, settings) == ["OI-008", "OI-030", "OI-038", "OI-014"]
    judged, _, _ = rules.plan(items, contacts, settings)
    assert not any(i["overdue"] for i in judged if i["id"] in ("OI-008", "OI-030", "OI-038", "OI-014"))
    del settings["heads_up"]
    assert rules.due_soon(items, settings) == []
    assert rules.plan(items, contacts, settings)[0] == judged  # stages and counts do not depend on it
