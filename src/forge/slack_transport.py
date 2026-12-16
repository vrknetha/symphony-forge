"""Receive Slack Socket Mode events on one connection per person."""
from collections import OrderedDict
import logging
import os
from pathlib import Path
import re
import signal
import threading
from threading import Event, Lock, Thread

from slack_sdk import WebClient
from slack_sdk.socket_mode import SocketModeClient
from slack_sdk.socket_mode.response import SocketModeResponse

from forge import slack, slack_format, slack_inbox, slack_post

HUMAN_ADDRESS = re.compile(r"^\s*(?:forge-all(?=\s|$)|<@([^>\s]+)>(?:[ \t]+([^\s:]+):|(?=\s|$)))")
BOT_ADDRESS = re.compile(r"^(?:forge-all|<@([^>\s]+)>(?:[ \t]+([^\s:]+):)?)$")
BOT_FROM = re.compile(r"^From ([UW][A-Za-z0-9]+) ([^\s:]+)$")


def _socket_connected(client) -> bool:
    check = getattr(client, "is_connected", None)
    if callable(check):
        try:
            return bool(check())
        except Exception:
            return False
    return True


def listen(directory: Path, config: dict) -> None:
    user = config["user_id"]
    projects, channel_tokens, channel_main, session_checkouts = slack.channel_routing(config)
    owners = config["bots"]
    people_uids = set((config.get("people") or {}).values())
    humans = {user, *owners.values(), *people_uids}
    other_bot_owners = {owner for owner in owners.values() if owner != user}
    seen = OrderedDict()
    outcomes: OrderedDict[tuple[str, str], dict] = OrderedDict()
    lock = Lock()
    logger = logging.getLogger("forge.slack")
    sdk_log = logging.Logger("forge.slack.sdk")
    sdk_log.disabled = True
    stop = Event()
    web_client = WebClient(token=config["bot_token"], logger=sdk_log)
    react_client = slack_post.reaction_client(config["bot_token"])
    bot_user = config.get("bot_user_id")
    if not bot_user:
        try:
            auth = web_client.auth_test()
            resolved = (
                auth.get("user_id")
                if hasattr(auth, "get") and auth.get("ok", True)
                else None
            )
        except Exception:
            resolved = None
            logger.warning(
                "Could not resolve Slack bot user ID via auth.test; "
                "set bot_user_id in slack.toml to accept bot mentions."
            )
        if isinstance(resolved, str) and resolved.startswith(("U", "W")):
            bot_user = resolved
    targets = {user, bot_user} if bot_user else {user}

    def _resolve_delivery(channel: str, ts: str, *, delivered: bool) -> None:
        reaction = None
        key = (channel, ts)
        with lock:
            state = outcomes.get(key)
            if state is None:
                return
            state["remaining"] -= 1
            if delivered:
                state["delivered"] = True
                if not state["reacted"]:
                    state["reacted"] = True
                    reaction = "eyes"
            elif state["remaining"] <= 0 and not state["delivered"] and not state["reacted"]:
                state["reacted"] = True
                reaction = "warning"
            if state["remaining"] <= 0:
                outcomes.pop(key, None)
        if reaction is not None:
            slack_post.add_reaction(react_client, channel, ts, reaction, logger)

    local = slack_inbox.LocalInbox(
        directory,
        user,
        projects,
        session_checkouts=session_checkouts,
        on_delivered=lambda ch, ts: _resolve_delivery(ch, ts, delivered=True),
        on_failed=lambda ch, ts: _resolve_delivery(ch, ts, delivered=False),
    )

    def event(client, request):
        if request.envelope_id:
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
        text, timestamp, event_id = message.get("text"), message.get("ts"), payload.get("event_id")
        raw_thread = message.get("thread_ts")
        if raw_thread is None:
            thread = timestamp
            is_thread_reply = False
        else:
            thread = raw_thread
            is_thread_reply = isinstance(raw_thread, str) and bool(raw_thread) and raw_thread != timestamp
        if not all(isinstance(value, str) and value for value in (text, timestamp, event_id, thread)):
            return
        is_bot = bool(message.get("bot_id") or message.get("subtype") == "bot_message")

        def _record_event_once() -> bool:
            with lock:
                if event_id in seen:
                    return False
                seen[event_id] = None
                if len(seen) > 4096:
                    seen.popitem(last=False)
            return True

        def _clear_tracked_once(session_filter: str | None = None) -> None:
            if _record_event_once():
                local.untrack_thread(channel, thread, session=session_filter)

        def _mark_ambiguous_once() -> None:
            if _record_event_once():
                local.mark_thread_ambiguous(channel, thread)

        via: str | None = None
        is_broadcast = False
        track_explicit = False
        configured = projects[channel]
        if is_bot:
            owner = owners.get(message.get("bot_id"))
            if not owner:
                return
            lines = text.splitlines()
            if not lines:
                return
            address = BOT_ADDRESS.match(lines[0].strip())
            if not address:
                unaddr_origin = BOT_FROM.match(lines[0].strip())
                if unaddr_origin and unaddr_origin.group(1) == owner and is_thread_reply:
                    tracked = local.tracked_thread_session(channel, thread)
                    if tracked is not None and (owner != user or unaddr_origin.group(2) != tracked):
                        _mark_ambiguous_once()
                return
            if len(lines) < 2:
                return
            origin = BOT_FROM.match(lines[1].strip())
            if not origin:
                return
            from_user, sender_session = origin.groups()
            if from_user != owner:
                return
            sender = owner
            body = "\n".join(lines[2:])
            target, session = address.groups()
            if target is None:
                is_broadcast = True
                sessions = configured
            elif target not in targets:
                is_human_reply = (
                    sender == user
                    and session is None
                    and target not in other_bot_owners
                    and target in people_uids
                    and slack_format.parse_kind(body, default="ask")[0] != "handoff"
                )
                if not is_human_reply:
                    _clear_tracked_once()
                return
            else:
                if session is None:
                    main_target = channel_main[channel]
                    if main_target is None:
                        if sender != user:
                            _clear_tracked_once()
                        return
                    sessions = [main_target]
                else:
                    resolved = channel_tokens[channel].get(session)
                    if resolved is None:
                        _clear_tracked_once()
                        return
                    sessions = [resolved]
                track_explicit = True
            sessions = [name for name in sessions if not (sender == user and name == sender_session)]
            if not sessions:
                if is_broadcast:
                    _mark_ambiguous_once()
                return
        else:
            sender = message.get("user")
            sender_session = None
            if not sender or sender not in humans:
                return
            address = HUMAN_ADDRESS.match(text)
            if address:
                body = text[address.end():]
                target, session = address.groups()
                if target is None:
                    is_broadcast = True
                    sessions = configured
                elif target not in targets:
                    _clear_tracked_once()
                    return
                else:
                    if session is None:
                        main_target = channel_main[channel]
                        if main_target is None:
                            _clear_tracked_once()
                            return
                        sessions = [main_target]
                    else:
                        resolved = channel_tokens[channel].get(session)
                        if resolved is None:
                            _clear_tracked_once()
                            return
                        sessions = [resolved]
                    track_explicit = True
            else:
                if not is_thread_reply or text.lstrip().startswith("<@"):
                    return
                tracked = local.tracked_thread_session(channel, thread)
                if tracked is None:
                    return
                body = text
                sessions = [tracked]
                via = "thread_follow"
        with lock:
            if event_id in seen:
                return
            seen[event_id] = None
            # shortcut: recent IDs only, expand if Slack retries outlive this window.
            if len(seen) > 4096:
                seen.popitem(last=False)
            outcomes[(channel, timestamp)] = {
                "remaining": len(sessions),
                "delivered": False,
                "reacted": False,
            }
            if len(outcomes) > 4096:
                outcomes.popitem(last=False)
        if is_broadcast:
            local.mark_thread_ambiguous(channel, thread)
        elif track_explicit and len(sessions) == 1:
            prev_session = local.tracked_thread_session(channel, thread)
            if prev_session is not None and prev_session != sessions[0]:
                local.untrack_thread(channel, thread, session=prev_session)
        kind, _ = slack_format.parse_kind(body, default="ask")
        receipt = {
            "text": text, "channel": channel, "event_id": event_id,
            "sender": sender, "ts": timestamp, "thread_ts": thread,
            "kind": kind,
        }
        if sender_session is not None:
            receipt["sender_session"] = sender_session
        if via is not None:
            receipt["via"] = via
        for name in sessions:
            status, codex_thread = local.deliver(channel, name, receipt)
            if track_explicit and len(sessions) == 1 and status in ("delivered", "buffered", "overflow"):
                local.track_thread(channel, thread, name, explicit=True)
            if status == "delivered":
                _resolve_delivery(channel, timestamp, delivered=True)
            elif status == "overflow":
                logger.warning(
                    "Slack re-arm queue overflowed for session %s; oldest undelivered message "
                    "was dropped. Check the Slack channel for missed messages.",
                    name,
                )
            elif status == "unregistered":
                logger.warning(
                    "Slack message for session %s was not delivered because no coordinator is "
                    "armed or bound; run forge-slack wait %s or forge-slack bind %s.",
                    name, name, name,
                )
                _resolve_delivery(channel, timestamp, delivered=False)
            elif status == "queued_unresumed":
                logger.warning(
                    "Slack message was queued for Codex session %s (thread %s), but the thread "
                    "did not resume. Start the local Codex daemon or run `codex resume %s` "
                    "instead of resending.",
                    name, codex_thread, codex_thread,
                )
                _resolve_delivery(channel, timestamp, delivered=False)
            elif status == "failed":
                logger.warning(
                    "Slack message could not be delivered to session %s. Check that the "
                    "coordinator is running and retry.",
                    name,
                )
                _resolve_delivery(channel, timestamp, delivered=False)

    inbox_path = slack_inbox.inbox(directory, user)
    pid_path = slack_inbox.pid_file(directory, user)
    with slack_inbox.open_inbox(inbox_path) as server:
        slack_inbox.write_pid_file(pid_path, os.getpid())
        inbox_thread = Thread(target=local.serve, args=(server, stop), daemon=True)
        inbox_thread.start()
        client = SocketModeClient(
            app_token=config["app_token"],
            auto_reconnect_enabled=True,
            logger=sdk_log,
            web_client=web_client,
        )
        local.set_is_connected(lambda: _socket_connected(client))

        def _handle_sigterm(_signum, _frame) -> None:
            stop.set()

        previous_sigterm = None
        installed_sigterm = False
        if threading.current_thread() is threading.main_thread():
            previous_sigterm = signal.signal(signal.SIGTERM, _handle_sigterm)
            installed_sigterm = True
        close_error: Exception | None = None
        try:
            client.socket_mode_request_listeners.append(event)
            client.connect()
            if not stop.is_set():
                local.set_connected(True)
                stop.wait()
        except Exception:
            raise ValueError("Slack Socket Mode failed. Check the app token and the connection.") from None
        finally:
            local.set_connected(False)
            stop.set()
            if installed_sigterm:
                signal.signal(signal.SIGTERM, previous_sigterm)
            try:
                client.close()
            except Exception as err:
                close_error = err
                logger.warning("Slack Socket Mode close failed (%s).", type(err).__name__)
            inbox_thread.join(timeout=2)
            slack_inbox.remove_pid_file(pid_path, os.getpid())
        if close_error is not None:
            raise ValueError(
                f"Slack Socket Mode did not close cleanly ({type(close_error).__name__})."
            ) from None
