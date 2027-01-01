# Loose Ends

Built solo in 24 hours for a hackathon, for the Outstanding Items Chaser project.

[Watch the demo video](https://youtu.be/RgVLq9wINoc)

**The problem.** A project manager runs several projects and waits on dozens of people for drawings, reports and approvals. Finding out who is late, who was already reminded and who needs a tougher email is slow, and chasing them is easy to forget.

**What it does.** Loose Ends loads the Excel file, shows what is overdue, and writes one reminder email per person. The project manager reads each email and approves it. When an item arrives, they mark it received and it leaves the list.

![Overdue items by project. Each row shows who the item is waiting on, how many days late it is and how firm the next reminder should be.](docs/overdue.png)

![A friendly email next to a firm one, both waiting for approval.](docs/emails.png)

Both pictures use the sample file.

## Start it

You need [uv](https://docs.astral.sh/uv/) and [Ollama](https://ollama.com/). The AI model runs on your own computer, so there is no account, key or cost.

```
ollama pull qwen3.8:27b
uv sync
uv run uvicorn app.main:app --port 3000
```

Open http://localhost:3000 and choose **Use the sample file**, or load `data/sample.xlsx`.

The model is a 17 GB download. It was tested on a graphics card with 24 GB of memory, where each email takes about two seconds. To use another Ollama model, set `LOOSE_ENDS_MODEL` to its name before starting. Only `qwen3.8:27b` was tested. Without a model, everything except writing emails and reading replies still works, and the screen says that the model did not answer.

## The steps

1. **Load the Excel file.**
2. **See what is overdue**, by project or by person. Each row shows the days late, how many reminders were sent and when the next one is due. Click a row to see the date of the last one. A label shows how firm the next reminder should be: friendly, firm or escalate. If someone has no email address, the row says to phone them instead. Two closed boxes beside the table open with a click: "Needs a person" lists what the file does not say clearly enough, and the other lists what is due in the next 3 days. The number of days comes from "Heads-up window (days)" in the Settings tab, and that box is hidden if the row is missing.
3. **Write the emails.** Friendly and firm emails appear side by side, with the escalations below. The list on the left jumps to a person. Each email shows its six checks, and the reason if one fails.
4. **Approve an email**, or edit it first. Then **mark an item received** and it leaves the list. **Undo** in the message bar takes that back until your next action.

Two extras:

- **Read a reply.** Paste what someone wrote back. The AI suggests an update for each item and shows the words it used. Nothing changes until you accept it.
- **Save the updated Excel file.** It is a copy of your file with the new statuses, reminder counts, dates and notes filled in.

The Settings button at the top opens the settings. They change today's date, the days between reminders and the number of reminders before escalation. The lists update when you save them.

## What the AI does, and what it does not

| Job | Done by |
| --- | --- |
| What is overdue, by how many days, and what is due soon | Code |
| Which stage each item is at, and who to copy | Code |
| Greeting, project names, "requested by" marks and signature | Code |
| The wording of each email | AI |
| Finding updates in a pasted reply | AI |
| Checking both | Code |
| Approving an email or accepting an update | A person |

### Checks on every email

1. Every item is listed.
2. Each due date matches the file.
3. There is no date or number that is not in the file.
4. No other person or project is named.
5. There is no made-up deadline or threat.
6. The wording fits the stage. For example, a friendly email does not mention escalating, and an escalation says what the item is holding up.

If a check fails, the AI gets one chance to fix the email. If it fails again, the email says **Needs review** and cannot be approved until a person ticks "I checked this email myself". Emails edited by hand go through the same checks.

### Checks on every reply

The quoted words must really be in the reply and must name the item. If they fit another of that person's items just as well, a person decides. A promised date must match the quoted words, so "Thursday" is worked out by code too. Words such as "hope" and "should" are not accepted as a promise. Anything else is marked **Needs review**.

## The difficult cases in the file

- **Avery Stone** owes four items at three different stages, asked for by two people. They get one email, written at the highest stage, with their escalation contact copied. Items the other person asked for are marked.
- **Omar Haddad and Wesley Tan** are ready to escalate but have no escalation contact. The email goes to them alone, and the screen asks who to copy.
- **Felix Arsenault** has no email address. No email is written, and the screen says to phone them.
- **One item is due before it was requested, and one has no due date.** Both are left out of the emails until someone corrects the dates.

## How well it works

Unit tests cover the rules, the checks and the approval steps:

```
uv run pytest
```

A second set tests the AI itself with [promptfoo](https://www.promptfoo.dev/) (needs Node and the model running):

```
cd evals
PROMPTFOO_PYTHON=../.venv/bin/python npx promptfoo@latest eval -c promptfooconfig.json -j 1 --no-cache
```

| Test | Result |
| --- | --- |
| Emails for all 13 people that pass every check | 13 of 13, all on the first try |
| Replies where every item was read exactly as expected | 10 of 13 |
| Replies with no wrong "sent" or "promised" update offered as safe | 13 of 13 |

The emails are scored by the app's own checks, so that row does not prove that the wording is good. The expected answers for replies were written before the first run, except for the groundwater reply, described below.

**The three replies it did not read as expected**

- "I hope to have the final traffic study to you by January 8." The AI called this a promise. A check stopped it because of the word "hope".
- "I'll send the unit mix once the markup is approved." It should say that they need something from us. The AI said "no clear date".
- "You will have the unit area schedule on February 30." It should be marked for review because the date does not exist. The AI said "no clear date" and did not mention the odd date.

**A mistake found by using the app.** A reply said "The groundwater addendum is not finished". That item was already marked received, so the AI attached the sentence to the only item the person still owed, a test pit proposal. No check caught it. This is fixed: the quoted words must now name the item, and this reply is part of the test set.

## What is made up or simulated

- **Sending is simulated.** Approving an email records it and counts the reminder. Nothing is sent, and there is no email connection.
- All people, companies and projects come from the sample file, which is made up.
- The three example replies on the Replies tab were made up for this entry. The AI reads them live.

## What does not work yet

- It only reads replies that you paste in. A promise made by phone has to be typed in by hand.
- A promised date is saved in the item's notes, but it does not pause the next reminder.
- The check for made-up facts covers dates, numbers, names and threats. It cannot catch every false sentence, so a person must still read each email.
- The check that a reply names the item compares words. "I will send it Friday" goes to review even when only one item is open.
- The Excel file must have the same tabs and column names as the sample.
- It is for one person on one computer. There is no sign-in.
- The "Due in the next 3 days" list is only for looking. The tool does not write a friendly note before an item is due.
- It works with one file at a time. Loading another replaces the list, so save the updated Excel file first.
- Changes made in Settings are not saved in the updated Excel file. Change them in the file's Settings tab to keep them.

## Built with

- **AI tools:** Claude Code (planning, code, tests and this text), Codex (code review, a final test and a second opinion on which project to choose), Gemini (a final check of the video script and this README), and `qwen3.8:27b` through Ollama, which is the model in the app and also reviewed the wording on the screen.
- **Ready-made code:** FastAPI, Uvicorn, openpyxl, python-multipart, uv, pytest, promptfoo and Playwright. The font, Inter, loads from Google Fonts. Without internet, the page uses the computer's own fonts.
