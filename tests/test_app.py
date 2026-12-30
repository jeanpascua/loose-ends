import io

import openpyxl
import pytest
from fastapi.testclient import TestClient

from app import ai, db, main
from tests.conftest import SAMPLE


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "PATH", tmp_path / "test.db")
    main.job.update(running=False, done=0, total=0, now=None, error=None)
    client = TestClient(main.app, headers={"X-Loose-Ends": "1"})
    assert client.post("/api/upload", files={"file": ("my list.xlsx", SAMPLE)}).status_code == 200
    return client


def person(client, name):
    return next((p for p in client.get("/api/state").json()["people"] if p["name"] == name), None)


def item(client, id):
    return next(i for i in client.get("/api/state").json()["items"] if i["id"] == id)


GOOD = ("Hi Sofia,\n\n- Project Alder: Coordinated floor plans, levels 2 to 6 was due December 18, 2026.\n\n"
        "What date will you deliver it?\n\nDana Kessler")


def test_approve_counts_the_reminder_and_empties_the_queue(client):
    mark = person(client, "Sofia Marchetti")["fingerprint"]
    email = {"person": "Sofia Marchetti", "fingerprint": mark, "subject": "Floor plans", "body": GOOD}
    assert client.post("/api/approve", json=email).status_code == 200
    assert (item(client, "OI-007")["sent"], item(client, "OI-007")["last"]) == (2, "2026-12-29")
    assert person(client, "Sofia Marchetti") is None
    assert len(client.get("/api/state").json()["outbox"]) == 1
    assert client.post("/api/approve", json=email).status_code == 404  # no double send


def test_failed_check_blocks_approval_until_a_person_confirms(client):
    mark = person(client, "Sofia Marchetti")["fingerprint"]
    email = {"person": "Sofia Marchetti", "fingerprint": mark, "subject": "Plans", "body": GOOD + " By Friday."}
    assert client.post("/api/approve", json=email).status_code == 409
    assert client.post("/api/approve", json={**email, "checked_by_person": True}).status_code == 200


def test_old_draft_cannot_be_approved_after_the_facts_change(client):
    mark = person(client, "Avery Stone")["fingerprint"]
    client.post("/api/received", json={"id": "OI-002"})
    reply = client.post("/api/approve", json={"person": "Avery Stone", "fingerprint": mark, "subject": "x", "body": "x"})
    assert reply.status_code == 409 and "changed" in reply.json()["detail"]


def test_received_item_leaves_the_list_and_is_in_the_saved_file(client):
    client.post("/api/received", json={"id": "OI-005"})
    assert not item(client, "OI-005")["overdue"]
    wb = openpyxl.load_workbook(io.BytesIO(client.get("/api/export").content))
    row = next(r for r in wb["Register"].iter_rows(values_only=True) if r[0] == "OI-005")
    assert "Received" in row and any(str(c).startswith("2026-12-29") for c in row)
    assert wb.sheetnames == openpyxl.load_workbook(io.BytesIO(SAMPLE)).sheetnames


def test_fixing_problems_unblocks_the_email(client):
    client.post("/api/email", json={"person": "Felix Arsenault", "email": "felix@example.com"})
    client.post("/api/escalation", json={"person": "Omar Haddad", "name": "Lee Park", "email": "lee@example.com"})
    client.post("/api/dates", json={"id": "OI-020", "due": "2026-12-20"})
    assert person(client, "Felix Arsenault")["blocked"] is None
    assert person(client, "Omar Haddad")["cc"]["name"] == "Lee Park"
    assert item(client, "OI-020")["overdue"]


def test_model_down_is_reported_and_nothing_is_made_up(client, monkeypatch):
    monkeypatch.setattr(ai, "URL", "http://127.0.0.1:9/api/chat")
    main.job.update(running=True, total=1)
    main.write_all(["Sofia Marchetti"])
    state = client.get("/api/state").json()
    assert "did not answer" in state["job"]["error"] and not person(client, "Sofia Marchetti")["draft"]
    assert client.post("/api/reply", json={"person": "Sofia Marchetti", "text": "Sent."}).status_code == 503


def test_reply_changes_nothing_until_a_person_accepts(client, monkeypatch):
    monkeypatch.setattr(ai, "ask", lambda *_: {"updates": [
        {"item_id": "OI-007", "kind": "sent", "promised_date": None, "quote": "Plans attached"}]})
    client.post("/api/reply", json={"person": "Sofia Marchetti", "text": "Plans attached."})
    assert item(client, "OI-007")["status"] == "Open"
    reply = client.get("/api/state").json()["replies"][0]
    accept = {"reply": reply["id"], "index": 0, "action": "received"}
    assert client.post("/api/apply", json=accept).status_code == 200
    assert item(client, "OI-007")["status"] == "Received"
    assert client.post("/api/apply", json=accept).status_code == 409


@pytest.mark.parametrize("content", [b"not excel", b""])
def test_bad_file_is_refused_and_the_old_list_is_kept(client, content):
    assert client.post("/api/upload", files={"file": ("x.xlsx", content)}).status_code == 400
    assert len(client.get("/api/state").json()["items"]) > 30


def test_requests_from_other_websites_are_refused(client):
    assert client.post("/api/sample", headers={"X-Loose-Ends": ""}).status_code == 403
    assert client.get("/api/state", headers={"Host": "evil.example"}).status_code == 403


def test_a_note_cannot_become_a_formula(client):
    with db.connect() as con:
        row = db.items(con)[0]
        row["notes"] = '=HYPERLINK("http://evil.example")'
        db.save_item(con, row)
    ws = openpyxl.load_workbook(io.BytesIO(client.get("/api/export").content))["Register"]
    cell = next(c for r in ws.iter_rows() for c in r if str(c.value).startswith("=HYPER"))
    assert cell.data_type == "s"


def edited(change):
    wb = openpyxl.load_workbook(io.BytesIO(SAMPLE))
    change(wb)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def second_due(wb):
    wb["Register"].cell(row=1, column=wb["Register"].max_column + 1, value="Date due")


def second_contact(wb):
    row = [c.value for c in wb["Contacts"][2]]
    wb["Contacts"].append([row[0], *["other"] * (len(row) - 1)])


@pytest.mark.parametrize("change, message", [(second_due, "Date due"), (second_contact, "twice")])
def test_unclear_files_are_refused_with_the_reason(client, change, message):
    reply = client.post("/api/upload", files={"file": ("x.xlsx", edited(change))})
    assert reply.status_code == 400 and message in reply.json()["detail"]


def test_two_reminders_on_one_day_are_not_allowed(client):
    settings = {"today": "2026-12-29", "days_between": 0, "before_escalation": 2}
    assert client.post("/api/settings", json=settings).status_code == 422


def test_reply_is_dropped_if_the_list_changes_while_it_is_read(client, monkeypatch):
    def slow(*_):
        client.post("/api/received", json={"id": "OI-007"})
        return {"updates": []}
    monkeypatch.setattr(ai, "ask", slow)
    assert client.post("/api/reply", json={"person": "Sofia Marchetti", "text": "Plans attached."}).status_code == 409
    assert client.get("/api/state").json()["replies"] == []


def test_heads_up_window_survives_saving_settings_and_is_optional(client):
    new = {"today": "2026-12-30", "days_between": 10, "before_escalation": 2}
    assert client.post("/api/settings", json=new).status_code == 200
    state = client.get("/api/state").json()
    assert state["settings"] == {**new, "heads_up": 3}
    assert state["soon"] == ["OI-030", "OI-038", "OI-014"]

    wb = openpyxl.load_workbook(io.BytesIO(SAMPLE))
    row = next(r for r in wb["Settings"].iter_rows() if r[0].value == "Heads-up window (days)")
    wb["Settings"].delete_rows(row[0].row)
    out = io.BytesIO()
    wb.save(out)
    assert client.post("/api/upload", files={"file": ("list.xlsx", out.getvalue())}).status_code == 200
    state = client.get("/api/state").json()
    assert "heads_up" not in state["settings"] and state["soon"] == []
    assert sum(i["overdue"] for i in state["items"]) == 24


def test_undo_received_restores_the_item_and_its_draft(client):
    with db.connect() as con:  # an open item can already carry a received date in the file
        odd = next(i for i in db.items(con) if i["id"] == "OI-007")
        db.save_item(con, {**odd, "received": "2026-12-20"})
    mark = person(client, "Sofia Marchetti")["fingerprint"]
    client.post("/api/draft", json={"person": "Sofia Marchetti", "fingerprint": mark, "subject": "Plans", "body": GOOD})
    before = client.get("/api/state").json()
    assert person(client, "Sofia Marchetti")["draft"]
    client.post("/api/received", json={"id": "OI-007"})
    assert person(client, "Sofia Marchetti") is None
    with db.connect() as con:
        con.execute("DELETE FROM drafts")
    assert client.post("/api/undo", json={"id": "OI-007"}).status_code == 200
    assert client.get("/api/state").json() == before
    assert client.post("/api/undo", json={"id": "OI-007"}).status_code == 409  # only once


def test_only_the_last_received_item_can_be_undone(client):
    client.post("/api/received", json={"id": "OI-005"})
    client.post("/api/received", json={"id": "OI-007"})
    assert client.post("/api/undo", json={"id": "OI-005"}).status_code == 409
    assert item(client, "OI-005")["status"] == "Received"
    assert client.post("/api/undo", json={"id": "OI-007"}).status_code == 200
    assert item(client, "OI-007")["status"] == "Open"


def test_spaces_alone_are_refused_as_an_email_or_a_reply(client, monkeypatch):
    monkeypatch.setattr("app.ai.read_reply", lambda *_: pytest.fail("the AI must not be asked about an empty reply"))
    assert client.post("/api/reply", json={"person": "Avery Stone", "text": "     "}).status_code == 422
    assert client.get("/api/state").json()["replies"] == []
    mark = person(client, "Sofia Marchetti")["fingerprint"]
    for blank in ({"subject": "  ", "body": GOOD}, {"subject": "Floor plans", "body": " \n "}):
        assert client.post("/api/approve", json={"person": "Sofia Marchetti", "fingerprint": mark, **blank}).status_code == 422
