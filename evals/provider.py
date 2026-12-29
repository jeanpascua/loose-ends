"""Lets promptfoo call the app's own AI code, so the test covers what the app really does."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
from app import ai, loader, rules  # noqa: E402

ITEMS, CONTACTS, SETTINGS = loader.load((ROOT / "data" / "sample.xlsx").read_bytes())


def reply(person, text, closed=""):
    """One outcome per item: "review" when a check stopped it, otherwise what the AI suggests."""
    theirs = [i for i in ITEMS if i["person"] == person]
    owed = [i for i in theirs if i["status"] == "Open" and i["id"] != closed]
    result = ai.read_reply(text, person, owed, SETTINGS["today"], theirs)
    out = {}
    for u in result["updates"]:
        out[u["item_id"]] = "review" if u["problems"] else " ".join(filter(None, [u["kind"], u["promised_date"]]))
    return out, result


def email(person):
    judged, people, _ = rules.plan(ITEMS, CONTACTS, SETTINGS)
    who = next(p for p in people if p["name"] == person)
    mine = [next(i for i in judged if i["id"] == x) for x in who["items"]]
    everyone = ({c["name"] for c in CONTACTS} | {c["esc_name"] for c in CONTACTS} | {i["person"] for i in ITEMS}
                | {i["requester"] for i in ITEMS} | {i["project"] for i in ITEMS}) - {""}
    draft = ai.write_email(who, mine, SETTINGS, everyone)
    return {"passed": all(c["ok"] for c in draft["checks"]), "first_try": draft["attempts"] == 1}, draft


def call_api(prompt, options, context):
    v = context["vars"]
    try:
        out, raw = email(v["person"]) if v["job"] == "email" else reply(v["person"], v["text"], v.get("closed", ""))
    except ai.ModelDown as error:
        return {"error": str(error)}
    return {"output": json.dumps(out, sort_keys=True), "metadata": {"raw": raw}}
