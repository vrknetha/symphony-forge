"""Receive Slack Socket Mode events on one connection per person."""
import logging
import re
from collections import OrderedDict
from pathlib import Path
from threading import Event, Lock

from slack_sdk import WebClient
from slack_sdk.socket_mode import SocketModeClient
from slack_sdk.socket_mode.response import SocketModeResponse

from forge import slack_inbox


def listen(directory: Path, config: dict) -> None:
    user = config["user_id"]
    projects = {project["channel"]: project["sessions"] for project in config["projects"].values()}
    owners = config["bots"]
    humans = {user, *owners.values()}
    seen = OrderedDict()
    lock = Lock()
    logger = logging.getLogger("forge.slack")
    sdk_log = logging.Logger("forge.slack.sdk")
    sdk_log.disabled = True
    stop = Event()

    def event(client, request):
        client.send_socket_mode_response(SocketModeResponse(envelope_id=request.envelope_id))
        if request.type != "events_api":
            return
        payload = request.payload
        if payload.get("team_id") != config["team_id"]:
            return
        message = payload.get("event", {})
        channel = message.get("channel")
        if (message.get("type") != "message" or channel not in projects
                or message.get("subtype") not in (None, "bot_message", "file_share", "thread_broadcast")):
            return
        bot = message.get("bot_id")
        sender = owners.get(bot) if bot else message.get("user")
        text, timestamp, event_id = message.get("text"), message.get("ts"), payload.get("event_id")
        thread = message.get("thread_ts", timestamp)
        if not sender or sender not in humans or not all(
                isinstance(value, str) and value for value in (text, timestamp, event_id, thread)):
            return
        address = re.match(r"^\s*(?:forge-all(?:\s|$)|<@([^>]+)>(?:\s+([^\s:]+):)?)", text)
        if not address:
            return
        target, session = address.groups()
        sessions = projects[channel]
        if target is not None:
            if target != user or (session is not None and session not in sessions):
                return
            sessions = [session or sessions[0]]
        with lock:
            if event_id in seen:
                return
            seen[event_id] = None
            # shortcut: recent IDs only, expand if Slack retries outlive this window.
            if len(seen) > 4096:
                seen.popitem(last=False)
        receipt = {"text": text, "channel": channel, "event_id": event_id,
                   "sender": sender, "ts": timestamp, "thread_ts": thread}
        for name in sessions:
            try:
                path = slack_inbox.inbox(directory, user, channel, name)
                slack_inbox.deliver(path, receipt)
            except (OSError, ValueError):
                logger.warning("Slack message could not reach a local session.")

    lock_path = slack_inbox.inbox(directory, user, "", "").with_suffix(".lock")
    with slack_inbox.exclusive(lock_path):
        client = SocketModeClient(app_token=config["app_token"], logger=sdk_log,
                                  web_client=WebClient(token=config["bot_token"], logger=sdk_log))
        try:
            client.socket_mode_request_listeners.append(event)
            client.connect()
            stop.wait()
        except Exception:
            raise ValueError("Slack Socket Mode failed. Check the app token and the connection.") from None
        finally:
            client.close()
