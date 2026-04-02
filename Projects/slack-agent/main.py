import json
import logging
import os
import re
import sys
from pathlib import Path

from flask import Flask, request
from openai import OpenAI
from slack_bolt import App
from slack_bolt.adapter.flask import SlackRequestHandler

from rag import build_index, retrieve

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%S",
    stream=sys.stdout,
)
log = logging.getLogger("slack-bot")

# ---------------------------------------------------------------------------
# Load secrets
# ---------------------------------------------------------------------------
secrets_path = Path(__file__).parent / "secrets.json"
if secrets_path.exists():
    with secrets_path.open() as f:
        for k, v in json.load(f).items():
            os.environ.setdefault(k, v)

# ---------------------------------------------------------------------------
# Boot: build RAG index from knowledge-base/
# ---------------------------------------------------------------------------
log.info("Building RAG index...")
try:
    build_index()
    log.info("RAG index ready.")
except Exception:
    log.exception("Failed to build RAG index — bot cannot answer questions until this is resolved.")
    raise

# ---------------------------------------------------------------------------
# Clients
# ---------------------------------------------------------------------------
openai_client = OpenAI(api_key=os.environ["OPENAI_API_KEY"])
app = App(
    token=os.environ["SLACK_BOT_TOKEN"],
    signing_secret=os.environ["SLACK_SIGNING_SECRET"],
)
handler = SlackRequestHandler(app)

# ---------------------------------------------------------------------------
# In-memory state
# ---------------------------------------------------------------------------
bot_threads: set[str] = set()          # thread_ts values the bot has joined
thread_history: dict[str, list] = {}   # thread_ts -> [{role, content}, ...]
processed_events: set[str] = set()     # event ts already handled by app_mention

# ---------------------------------------------------------------------------
# System prompt
# ---------------------------------------------------------------------------
SYSTEM_PROMPT = """You are a slack assistant for Miles Data Co. This 

MANDATORY RULE — non-negotiable: 

When answering questions:
- Draw on the provided knowledge-base context when it is relevant.
- Maintain conversation continuity using the thread history supplied.
- Keep responses concise and useful for inter-team communication.
"""


# ---------------------------------------------------------------------------
# Core logic
# ---------------------------------------------------------------------------
def get_ai_response(user_text: str, thread_ts: str) -> str:
    log.info("Retrieving context for thread=%s query=%r", thread_ts, user_text[:80])
    try:
        chunks = retrieve(user_text)
    except Exception as e:
        log.exception("RAG retrieval failed for thread=%s [%s: %s]", thread_ts, type(e).__name__, e)
        raise

    context = "\n\n---\n\n".join(chunks)
    history = thread_history.get(thread_ts, [])
    log.debug("Retrieved %d chunks; thread history has %d messages", len(chunks), len(history))

    messages = (
        [{"role": "system", "content": SYSTEM_PROMPT}]
        + [{"role": "user", "content": f"Knowledge-base context:\n{context}"}]
        + history
        + [{"role": "user", "content": user_text}]
    )

    try:
        reply = (
            openai_client.chat.completions.create(model="gpt-4o", messages=messages)
            .choices[0]
            .message.content
        )
    except Exception as e:
        status_code = getattr(e, "status_code", None)
        error_code = getattr(e, "code", None)
        log.exception(
            "OpenAI request failed for thread=%s [%s: %s] status=%s code=%s",
            thread_ts, type(e).__name__, e, status_code, error_code,
        )
        raise

    log.info("OpenAI response received for thread=%s (%d chars)", thread_ts, len(reply))
    return reply


def handle_query(text: str, thread_ts: str, say) -> None:
    clean = re.sub(r"<@[A-Z0-9]+>", "", text).strip()
    if not clean:
        log.debug("Ignoring empty message in thread=%s", thread_ts)
        return

    try:
        reply = get_ai_response(clean, thread_ts)
    except Exception as e:
        status_code = getattr(e, "status_code", None)
        error_code = getattr(e, "code", None)
        log.exception(
            "Unhandled error in thread=%s [%s: %s] status=%s code=%s",
            thread_ts, type(e).__name__, e, status_code, error_code,
        )
        say(text="Sorry, something went wrong. Please try again.", thread_ts=thread_ts)
        return

    history = thread_history.setdefault(thread_ts, [])
    history.append({"role": "user", "content": clean})
    history.append({"role": "assistant", "content": reply})

    bot_threads.add(thread_ts)
    say(text=reply, thread_ts=thread_ts)


# ---------------------------------------------------------------------------
# Slack event handlers
# ---------------------------------------------------------------------------
@app.event("app_mention")
def handle_mention(event, say):
    thread_ts = event.get("thread_ts") or event["ts"]
    log.info("app_mention event ts=%s thread=%s user=%s", event["ts"], thread_ts, event.get("user"))
    processed_events.add(event["ts"])
    handle_query(event["text"], thread_ts, say)


@app.event("message")
def handle_message(event, say):
    # Skip bot messages, subtypes (edits, joins, etc.), and already-handled mentions
    if event.get("bot_id") or event.get("subtype"):
        return
    if event.get("ts") in processed_events:
        return

    # Only respond inside threads the bot is already participating in
    thread_ts = event.get("thread_ts")
    if not thread_ts or thread_ts not in bot_threads:
        return

    log.info("thread reply event ts=%s thread=%s user=%s", event.get("ts"), thread_ts, event.get("user"))
    handle_query(event.get("text", ""), thread_ts, say)


# ---------------------------------------------------------------------------
# Flask (Cloud Run)
# ---------------------------------------------------------------------------
flask_app = Flask(__name__)


@flask_app.route("/slack/events", methods=["POST"])
def slack_events():
    return handler.handle(request)


if __name__ == "__main__":
    flask_app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
