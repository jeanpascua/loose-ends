"""The web app. Run with: uv run uvicorn app.main:app --port 3000"""
import datetime as dt
import json
import re
import threading
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints

from . import ai, checks, db, loader, rules

ROOT = Path(__file__).parent.parent
MAX_BYTES = 5 * 1024 * 1024
app = FastAPI(title="Loose Ends")
lock = threading.RLock()  # one change to the register at a time
job = {"running": False, "done": 0, "total": 0, "now": None, "error": None}


@app.middleware("http")
async def same_site_only(request: Request, call_next):
    """The app has no sign-in, so refuse changes sent by other websites open in the same browser."""
    host = (request.headers.get("host") or "").rsplit(":", 1)[0]
    if host not in ("localhost", "127.0.0.1", "testserver"):
        return JSONResponse({"detail": "Open the app on localhost."}, 403)
    if request.method != "GET" and request.headers.get("x-loose-ends") != "1":
        return JSONResponse({"detail": "This request did not come from the app."}, 403)
    return await call_next(request)


def current(con):
    settings = json.loads(db.meta(con, "settings", "null"))
    if not settings:
        raise HTTPException(409, "Load an Excel file first.")
    items, contacts = db.items(con), db.contacts(con)
    judged, people, flags = rules.plan(items, contacts, settings)
    return settings, items, contacts, judged, people, flags


def everyone(items, contacts):
    """Every person and project named in the file, to catch a wrong name in an email."""
    return ({c["name"] for c in contacts} | {c["esc_name"] for c in contacts} | {i["person"] for i in items}
            | {i["requester"] for i in items} | {i["project"] for i in items}) - {""}


def items_of(person, judged):
    by_id = {i["id"]: i for i in judged}
    return [by_id[i] for i in person["items"]]


def pick(rows, key, value, message):
    for row in rows:
        if row[key] == value:
            return row
    raise HTTPException(404, message)


@app.get("/api/state")
def state():
    with lock, db.connect() as con:
        if not db.meta(con, "settings"):
            return {"loaded": False, "model": ai.MODEL}
        settings, _, contacts, judged, people, flags = current(con)
        drafts = db.drafts(con)
        for person in people:
            saved = drafts.get(person["name"])
            mark = rules.fingerprint(person, judged)  # before anything is added to person
            person["draft"] = saved[1] if saved and saved[0] == mark else None
            person["fingerprint"] = mark
        return {"loaded": True, "file": db.meta(con, "file"), "model": ai.MODEL, "settings": settings,
                "items": judged, "soon": rules.due_soon(judged, settings), "people": people, "flags": flags, "contacts": contacts,
                "outbox": db.log(con, "outbox"), "replies": db.log(con, "replies"), "job": dict(job)}


def load_file(name, content):
    if job["running"]:
        raise HTTPException(409, "Emails are being written. Wait for them to finish, then load a file.")
    try:
        items, contacts, settings = loader.load(content)
    except loader.BadFile as error:
        raise HTTPException(400, str(error)) from error
    if not items:
        raise HTTPException(400, "The Register tab has no items.")
    with lock, db.connect() as con:
        db.replace_all(con, name, content, items, contacts, settings)
    job.update(done=0, total=0, now=None, error=None)
    return {"items": len(items)}


@app.post("/api/sample")
def sample():
    return load_file("sample.xlsx", (ROOT / "data" / "sample.xlsx").read_bytes())


@app.post("/api/upload")
async def upload(file: UploadFile):
    content = await file.read(MAX_BYTES + 1)
    if len(content) > MAX_BYTES:
        raise HTTPException(400, "That file is over 5 MB.")
    return load_file(Path(file.filename or "register.xlsx").name, content)


class Settings(BaseModel):
    today: dt.date
    days_between: int = Field(ge=1, le=365)
    before_escalation: int = Field(ge=1, le=20)


@app.post("/api/settings")
def save_settings(new: Settings):
    with lock, db.connect() as con:
        settings, *_ = current(con)
        db.set_meta(con, "settings", json.dumps({**settings, **new.model_dump(mode="json")}))


def write_all(names):
    """Write drafts one after another. A draft is saved only if the facts have not changed meanwhile."""
    try:
        for name in names:
            job["now"] = name
            with lock, db.connect() as con:
                settings, items, contacts, judged, people, _ = current(con)
            person = next((p for p in people if p["name"] == name and not p["blocked"]), None)
            if person:
                mark = rules.fingerprint(person, judged)
                draft = ai.write_email(person, items_of(person, judged), settings, everyone(items, contacts))
                draft.update(edited=False, stage=person["stage"])
                with lock, db.connect() as con:
                    _, _, _, judged, people, _ = current(con)
                    same = next((p for p in people if p["name"] == name), None)
                    if same and rules.fingerprint(same, judged) == mark:
                        db.save_draft(con, name, mark, draft)
            job["done"] += 1
    except ai.ModelDown as error:
        job["error"] = str(error)
    except Exception as error:  # keep the screen honest if something else breaks
        job["error"] = f"Writing stopped: {type(error).__name__}. Drafts already written are kept."
        raise
    finally:
        job.update(running=False, now=None)


class Write(BaseModel):
    person: str | None = None


@app.post("/api/write")
def write(request: Write):
    with lock, db.connect() as con:
        _, _, _, judged, people, _ = current(con)
        drafts = db.drafts(con)
        if request.person:
            names = [p["name"] for p in people if p["name"] == request.person and not p["blocked"]]
        else:
            names = [p["name"] for p in people if not p["blocked"]
                     and drafts.get(p["name"], ("",))[0] != rules.fingerprint(p, judged)]
        if not names:
            raise HTTPException(409, "There is nothing to write.")
        if job["running"]:
            raise HTTPException(409, "Emails are already being written.")
        job.update(running=True, done=0, total=len(names), now=names[0], error=None)
    threading.Thread(target=write_all, args=(names,), daemon=True).start()


class Email(BaseModel):
    person: str
    fingerprint: str
    # Spaces alone count as empty.
    subject: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    body: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)]
    checked_by_person: bool = False


def check_current(con, email):
    settings, items, contacts, judged, people, _ = current(con)
    person = pick(people, "name", email.person, "This person has no reminder due any more.")
    if person["blocked"]:
        raise HTTPException(409, person["blocked"])
    if rules.fingerprint(person, judged) != email.fingerprint:
        raise HTTPException(409, "Something about this person's items changed. Write the email again.")
    results = checks.check_email(email.subject, email.body, person, items_of(person, judged), settings,
                                 everyone(items, contacts))
    return settings, items, judged, person, results


@app.post("/api/draft")
def edit_draft(email: Email):
    """Save a person's edit and run the same checks on it."""
    with lock, db.connect() as con:
        *_, person, results = check_current(con, email)
        saved = db.drafts(con).get(person["name"])
        draft = saved[1] if saved else {"attempts": 0, "caught": [], "stage": person["stage"]}
        draft.update(subject=email.subject, body=email.body, checks=results, edited=True)
        db.save_draft(con, person["name"], email.fingerprint, draft)
        return draft


@app.post("/api/approve")
def approve(email: Email):
    """Simulated send: the email goes to the outbox table and nowhere else."""
    with lock, db.connect() as con:
        settings, items, judged, person, results = check_current(con, email)
        failed = [r["name"] for r in results if not r["ok"]]
        if failed and not email.checked_by_person:
            raise HTTPException(409, "Some checks failed. Fix the email, or confirm you checked it yourself.")
        for item in items:
            if item["id"] in person["items"]:
                item["sent"] += 1
                item["last"] = settings["today"]
                db.save_item(con, item)
        record = {"person": person["name"], "to": person["email"], "cc": person["cc"], "sender": person["sender"],
                  "stage": person["stage"], "items": person["items"], "subject": email.subject, "body": email.body,
                  "failed_checks": failed, "date": settings["today"]}
        con.execute("INSERT INTO outbox (data) VALUES (?)", (json.dumps(record),))
        con.execute("DELETE FROM drafts WHERE person = ?", (person["name"],))


def add_note(item, note):
    item["notes"] = f'{item["notes"]} {note}'.strip()


def receive(con, item, today):
    if item["status"] != "Open":
        raise HTTPException(409, f'{item["id"]} is already {item["status"].lower()}.')
    item.update(status="Received", received=today)
    db.save_item(con, item)


class ItemId(BaseModel):
    id: str


@app.post("/api/received")
def received(request: ItemId):
    with lock, db.connect() as con:
        settings, items, *_ = current(con)
        item = pick(items, "id", request.id, "No such item.")
        before = {key: item[key] for key in ("id", "status", "received", "person")}
        receive(con, item, settings["today"])
        db.set_meta(con, "undo", json.dumps({**before, "marked": item["received"], "draft": db.drafts(con).get(item["person"])}))


@app.post("/api/undo")
def undo(request: ItemId):
    """Take back the last Mark received: the old status, the old received date, and the draft as it was."""
    with lock, db.connect() as con:
        _, items, *_ = current(con)
        before = json.loads(db.meta(con, "undo", "null"))
        item = pick(items, "id", request.id, "No such item.")
        if not before or before["id"] != item["id"] or (item["status"], item["received"]) != ("Received", before["marked"]):
            raise HTTPException(409, "This can no longer be undone.")
        item.update(status=before["status"], received=before["received"])
        db.save_item(con, item)
        if before["draft"]:
            db.save_draft(con, before["person"], *before["draft"])
        db.set_meta(con, "undo", "null")


class Dates(BaseModel):
    id: str
    due: dt.date
    requested: dt.date | None = None


@app.post("/api/dates")
def fix_dates(request: Dates):
    with lock, db.connect() as con:
        _, items, *_ = current(con)
        item = pick(items, "id", request.id, "No such item.")
        if request.requested and request.due < request.requested:
            raise HTTPException(400, "The due date is still before the date it was requested.")
        item["due"] = request.due.isoformat()
        if request.requested:
            item["requested"] = request.requested.isoformat()
        item["problems"] = [p for p in item["problems"] if "is not a date" not in p]
        db.save_item(con, item)


ADDRESS = r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$"


class Address(BaseModel):
    person: str
    email: str = Field(pattern=ADDRESS, max_length=200)
    name: str = Field(default="", max_length=100)


def contact_for(con, items, person):
    found = next((c for c in db.contacts(con) if c["name"] == person), None)
    item = pick(items, "person", person, "No such person.")
    return found or {"name": person, "org": item["org"], "party": item["party"], "email": "",
                     "esc_name": "", "esc_email": ""}


@app.post("/api/email")
def fix_email(request: Address):
    with lock, db.connect() as con:
        _, items, *_ = current(con)
        contact = contact_for(con, items, request.person)
        contact["email"] = request.email
        db.save_contact(con, contact)
        for item in items:
            if item["person"] == request.person:
                item["email"] = request.email
                db.save_item(con, item)


@app.post("/api/escalation")
def fix_escalation(request: Address):
    if not request.name.strip():
        raise HTTPException(400, "Give the name of the person to copy.")
    with lock, db.connect() as con:
        _, items, *_ = current(con)
        contact = contact_for(con, items, request.person)
        contact.update(esc_name=request.name.strip(), esc_email=request.email)
        db.save_contact(con, contact)


class Reply(BaseModel):
    person: str
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=3000)]


@app.post("/api/reply")
def read_reply(request: Reply):
    """Read a pasted reply. This only suggests updates; nothing in the register changes here."""
    with lock, db.connect() as con:
        settings, items, *_ = current(con)
    theirs = [i for i in items if i["person"] == request.person]
    owed = [i for i in theirs if i["status"] == "Open"]
    if not owed:
        raise HTTPException(409, f"{request.person} has no open items.")
    try:
        result = ai.read_reply(request.text, request.person, owed, settings["today"], theirs)
    except ai.ModelDown as error:
        raise HTTPException(503, str(error)) from error
    for update in result["updates"]:
        update["applied"] = None
    record = {"person": request.person, "text": request.text, "date": settings["today"], **result}
    with lock, db.connect() as con:
        now, items, *_ = current(con)
        if now["today"] != settings["today"] or [i for i in items if i["person"] == request.person] != theirs:
            raise HTTPException(409, "The list changed while the reply was being read. Read the reply again.")
        con.execute("INSERT INTO replies (data) VALUES (?)", (json.dumps(record),))


class Apply(BaseModel):
    reply: int
    index: int = Field(ge=0)
    action: str = Field(pattern="^(received|promised|note|ignore)$")
    date: dt.date | None = None


@app.post("/api/apply")
def apply(request: Apply):
    """A person decides what one suggested update does to the register."""
    with lock, db.connect() as con:
        settings, items, *_ = current(con)
        record = pick(db.log(con, "replies"), "id", request.reply, "No such reply.")
        if request.index >= len(record["updates"]):
            raise HTTPException(404, "No such update.")
        update = record["updates"][request.index]
        if update["applied"]:
            raise HTTPException(409, "This update was already handled.")
        item = pick(items, "id", update["item_id"], "No such item.")
        if request.action == "received":
            receive(con, item, settings["today"])
        elif request.action == "promised":
            if not request.date or request.date.isoformat() < settings["today"]:
                raise HTTPException(400, "Give the promised date. It cannot be in the past.")
            add_note(item, f'Promised for {request.date} (reply read {settings["today"]}).')
            db.save_item(con, item)
        elif request.action == "note":
            quote = re.sub(r"\s+", " ", update["quote"])[:200]
            add_note(item, f'Replied {settings["today"]}: "{quote}"')
            db.save_item(con, item)
        update["applied"] = request.action
        update["applied_date"] = request.date.isoformat() if request.date else None
        reply_id = record.pop("id")
        con.execute("UPDATE replies SET data = ? WHERE id = ?", (json.dumps(record), reply_id))


@app.get("/api/export")
def export():
    with lock, db.connect() as con:
        _, items, contacts, *_ = current(con)
        content = loader.save_copy(db.meta(con, "original"), items, contacts)
        stem = re.sub(r"[^A-Za-z0-9 _-]", "", Path(db.meta(con, "file")).stem) or "register"
    return Response(content, headers={"Content-Disposition": f'attachment; filename="{stem} updated.xlsx"'},
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.get("/")
def home():
    return FileResponse(ROOT / "static" / "index.html")


app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
