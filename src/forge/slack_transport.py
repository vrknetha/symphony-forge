"""Receive Slack Socket Mode events on one connection per person."""
from collections import OrderedDict
from decimal import Decimal, InvalidOperation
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
HUMAN_MENTION = re.compile(r"<@([^>|\s]+)(?:\|[^>\s]*)?>")
BOT_ADDRESS = re.compile(r"^(?:forge-all|<@([^>\s]+)>(?:[ \t]+([^\s:]+):)?)$")
BOT_FROM = re.compile(r"^From ([UW][A-Za-z0-9]+) ([^\s:]+)$")
HISTORY_CATCHUP_LIMIT = 100
HISTORY_MAX_PAGES = 50


def _parse_ts(value: str) -> Decimal | None:
    if not isinstance(value, str) or not value or not value[0].isdigit():
        return None
    try:
        parsed = Decimal(value)
    except InvalidOperation:
        return None
    return parsed if parsed.is_finite() and parsed >= 0 else None


def _client_session_id(client) -> str | None:
    getter = getattr(client, "session_id", None)
    if callable(getter):
        try:
            sid = getter()
            return sid if isinstance(sid, str) and sid else None
        except Exception:
            return None
    return None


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
    seen_ts: OrderedDict[tuple[str, str], None] = OrderedDict()
    outcomes: OrderedDict[tuple[str, str], dict] = OrderedDict()
    lock = Lock()
    catchup_lock = Lock()
    catchup_needed: set[str] = set(projects)
    live_high_water: dict[str, str] = {}
    last_catchup_session: list[str | None] = [None]
    initial_catchup_done = Event()
    logger = logging.getLogger("forge.slack")
    cursor_path = slack_inbox.cursor_file(directory, user)
    try:
        cursors = slack_inbox.read_cursors(cursor_path)
    except (OSError, ValueError):
        cursors = {}
        logger.warning("Could not read Slack cursor file; starting with empty catch-up cursors.")
    startup_cursors: dict[str, Decimal] = {
        ch: parsed
        for ch, ts in cursors.items()
        if (parsed := _parse_ts(ts)) is not None
    }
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
            elif (state["remaining"] <= 0 and not state["delivered"]
                  and not state["reacted"] and not state["warned"]):
                state["warned"] = True
                reaction = "warning"
            if state["remaining"] <= 0:
                outcomes.pop(key, None)
        if reaction is not None:
            slack_post.add_reaction(react_client, channel, ts, reaction, logger)

    def _mark_unarmed_warning(channel: str, ts: str) -> None:
        key = (channel, ts)
        should_warn = False
        with lock:
            state = outcomes.get(key)
            if state is None:
                return
            if not state["delivered"] and not state["warned"]:
                state["warned"] = True
                should_warn = True
        if should_warn:
            slack_post.add_reaction(react_client, channel, ts, "warning", logger)

    def _newer_ts(first: str | None, second: str | None) -> str | None:
        p1 = _parse_ts(first) if first is not None else None
        p2 = _parse_ts(second) if second is not None else None
        if p1 is None:
            return second if p2 is not None else None
        if p2 is None:
            return first
        return second if p2 > p1 else first

    def _persist_cursors(snapshot: dict[str, str]) -> None:
        try:
            slack_inbox.write_cursors(cursor_path, snapshot)
        except (OSError, ValueError):
            logger.warning("Could not save Slack cursor file.")

    def _record_live_ts(channel: str, ts: str) -> None:
        parsed = _parse_ts(ts)
        if parsed is None:
            return
        snapshot = None
        with lock:
            live_high_water[channel] = _newer_ts(live_high_water.get(channel), ts) or ts
            if channel in catchup_needed:
                return
            current = cursors.get(channel)
            current_parsed = _parse_ts(current) if current is not None else None
            if current_parsed is not None and parsed <= current_parsed:
                return
            cursors[channel] = ts
            snapshot = dict(cursors)
        if snapshot is not None:
            _persist_cursors(snapshot)

    local = slack_inbox.LocalInbox(
        directory,
        user,
        projects,
        session_checkouts=session_checkouts,
        on_delivered=lambda ch, ts: _resolve_delivery(ch, ts, delivered=True),
        on_failed=lambda ch, ts: _resolve_delivery(ch, ts, delivered=False),
    )
    for pending in local.pending_receipts():
        p_ch, p_ts, p_id = pending.get("channel"), pending.get("ts"), pending.get("event_id")
        if isinstance(p_id, str) and p_id:
            seen[p_id] = None
        if isinstance(p_ch, str) and p_ch and isinstance(p_ts, str) and p_ts:
            p_key = (p_ch, p_ts)
            seen_ts[p_key] = None
            state = outcomes.get(p_key)
            if state is None:
                outcomes[p_key] = {
                    "remaining": 1,
                    "delivered": False,
                    "reacted": False,
                    "warned": True,
                }
            else:
                state["remaining"] += 1

    def _process_message(message: dict, event_id: str, *, from_history: bool = False) -> None:
        channel = message.get("channel")
        if (message.get("type") != "message" or channel not in projects
                or message.get("subtype") not in (None, "bot_message", "file_share", "thread_broadcast")):
            return
        text, timestamp = message.get("text"), message.get("ts")
        parsed_ts = _parse_ts(timestamp) if isinstance(timestamp, str) and timestamp else None
        startup_floor = startup_cursors.get(channel)
        if parsed_ts is not None and startup_floor is not None and parsed_ts <= startup_floor:
            return
        try:
            _route_message(message, channel, text, timestamp, event_id)
        finally:
            if not from_history and isinstance(timestamp, str) and timestamp:
                _record_live_ts(channel, timestamp)

    def _route_message(
        message: dict,
        channel: str,
        text: object,
        timestamp: object,
        event_id: str,
    ) -> None:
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
        ts_key = (channel, timestamp)

        def _record_event_once() -> bool:
            with lock:
                if event_id in seen or ts_key in seen_ts:
                    return False
                seen[event_id] = None
                if len(seen) > 4096:
                    seen.popitem(last=False)
                seen_ts[ts_key] = None
                if len(seen_ts) > 4096:
                    seen_ts.popitem(last=False)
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
                tracked = (
                    local.tracked_thread_session(channel, thread)
                    if is_thread_reply and not text.lstrip().startswith("<@")
                    else None
                )
                if tracked is not None:
                    body = text
                    sessions = [tracked]
                    via = "thread_follow"
                elif any(match.group(1) in targets for match in HUMAN_MENTION.finditer(text)):
                    main_target = channel_main[channel]
                    if main_target is None:
                        return
                    body = text
                    sessions = [main_target]
                    track_explicit = True
                else:
                    return
        with lock:
            if event_id in seen or ts_key in seen_ts:
                return
            seen[event_id] = None
            # shortcut: recent IDs only, expand if Slack retries outlive this window.
            if len(seen) > 4096:
                seen.popitem(last=False)
            seen_ts[ts_key] = None
            if len(seen_ts) > 4096:
                seen_ts.popitem(last=False)
            outcomes[ts_key] = {
                "remaining": len(sessions),
                "delivered": False,
                "reacted": False,
                "warned": False,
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
            status, codex_thread = local.deliver(
                channel, name, receipt, buffer_unarmed=not is_broadcast,
            )
            if track_explicit and len(sessions) == 1 and status in (
                "delivered", "buffered", "overflow",
                "unregistered_buffered", "unregistered_overflow",
            ):
                local.track_thread(channel, thread, name, explicit=True)
            if status == "delivered":
                _resolve_delivery(channel, timestamp, delivered=True)
            elif status == "overflow":
                logger.warning(
                    "Slack re-arm queue overflowed for session %s; oldest undelivered message "
                    "was dropped. Check the Slack channel for missed messages.",
                    name,
                )
            elif status in ("unregistered", "unregistered_buffered", "unregistered_overflow"):
                logger.warning(
                    "Slack message for session %s was not delivered because no coordinator is "
                    "armed or bound; run forge-slack wait %s or forge-slack bind %s.",
                    name, name, name,
                )
                if status == "unregistered_overflow":
                    logger.warning(
                        "Slack re-arm queue overflowed for session %s; oldest undelivered message "
                        "was dropped. Check the Slack channel for missed messages.",
                        name,
                    )
                if status == "unregistered":
                    _resolve_delivery(channel, timestamp, delivered=False)
                else:
                    _mark_unarmed_warning(channel, timestamp)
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

    def event(client, request):
        if request.envelope_id:
            client.send_socket_mode_response(SocketModeResponse(envelope_id=request.envelope_id))
        if request.type != "events_api":
            return
        payload = request.payload
        if payload.get("team_id") != config["team_id"]:
            return
        message = payload.get("event", {})
        event_id = payload.get("event_id")
        if not isinstance(message, dict) or not isinstance(event_id, str) or not event_id:
            return
        _process_message(message, event_id, from_history=False)

    def _catchup_channels() -> None:
        history_fn = getattr(web_client, "conversations_history", None)
        if not callable(history_fn):
            with lock:
                catchup_needed.clear()
            return
        updated = False
        for channel in projects:
            if stop.is_set():
                return
            with lock:
                cursor_ts = cursors.get(channel)
            cursor_parsed = _parse_ts(cursor_ts) if cursor_ts is not None else None
            if cursor_parsed is None:
                try:
                    response = history_fn(channel=channel, limit=1)
                except Exception as err:
                    code = slack_post._error_code(err)
                    detail = f" ({code})" if code else f" ({type(err).__name__})"
                    logger.warning(
                        "Slack history catch-up failed for channel %s%s.", channel, detail,
                    )
                    continue
                if hasattr(response, "get") and not response.get("ok", True):
                    code = response.get("error")
                    detail = f" ({code})" if isinstance(code, str) and code else ""
                    logger.warning(
                        "Slack history catch-up failed for channel %s%s.", channel, detail,
                    )
                    continue
                raw_messages = response.get("messages") if hasattr(response, "get") else None
                if not isinstance(raw_messages, list):
                    continue
                baseline = "0"
                for msg in raw_messages:
                    if isinstance(msg, dict) and isinstance(msg.get("ts"), str):
                        baseline = _newer_ts(baseline, msg["ts"]) or baseline
                with lock:
                    target_ts = _newer_ts(baseline, live_high_water.get(channel)) or baseline
                    cursors[channel] = target_ts
                    catchup_needed.discard(channel)
                updated = True
                continue
            by_ts: dict[str, tuple[Decimal, dict]] = {}
            page_cursor: str | None = None
            seen_page_cursors: set[str] = set()
            failed = False
            for _ in range(HISTORY_MAX_PAGES):
                if stop.is_set():
                    return
                call_kwargs: dict[str, object] = {
                    "channel": channel,
                    "oldest": cursor_ts,
                    "inclusive": False,
                    "limit": HISTORY_CATCHUP_LIMIT,
                }
                if page_cursor is not None:
                    call_kwargs["cursor"] = page_cursor
                try:
                    response = history_fn(**call_kwargs)
                except Exception as err:
                    code = slack_post._error_code(err)
                    detail = f" ({code})" if code else f" ({type(err).__name__})"
                    logger.warning(
                        "Slack history catch-up failed for channel %s%s.", channel, detail,
                    )
                    failed = True
                    break
                if hasattr(response, "get") and not response.get("ok", True):
                    code = response.get("error")
                    detail = f" ({code})" if isinstance(code, str) and code else ""
                    logger.warning(
                        "Slack history catch-up failed for channel %s%s.", channel, detail,
                    )
                    failed = True
                    break
                raw_messages = response.get("messages") if hasattr(response, "get") else None
                if not isinstance(raw_messages, list):
                    failed = True
                    break
                for msg in raw_messages:
                    if not isinstance(msg, dict):
                        continue
                    msg_ts = msg.get("ts")
                    parsed = _parse_ts(msg_ts) if isinstance(msg_ts, str) else None
                    if parsed is None or parsed <= cursor_parsed:
                        continue
                    by_ts.setdefault(msg_ts, (parsed, msg))
                has_more = bool(response.get("has_more")) if hasattr(response, "get") else False
                meta = response.get("response_metadata") if hasattr(response, "get") else None
                next_cursor = meta.get("next_cursor") if isinstance(meta, dict) else None
                if (not has_more or not isinstance(next_cursor, str)
                        or not next_cursor or next_cursor in seen_page_cursors):
                    break
                seen_page_cursors.add(next_cursor)
                page_cursor = next_cursor
            if failed:
                continue
            candidates = sorted(
                ((parsed, msg_ts, msg) for msg_ts, (parsed, msg) in by_ts.items()),
                key=lambda item: item[0],
            )
            max_history_ts = cursor_ts
            for _parsed, msg_ts, msg in candidates:
                if stop.is_set():
                    return
                enriched = {**msg, "channel": channel}
                enriched.setdefault("type", "message")
                _process_message(enriched, f"history:{channel}:{msg_ts}", from_history=True)
                max_history_ts = _newer_ts(max_history_ts, msg_ts) or max_history_ts
            with lock:
                target_ts = _newer_ts(max_history_ts, live_high_water.get(channel)) or max_history_ts
                if target_ts is not None and cursors.get(channel) != target_ts:
                    cursors[channel] = target_ts
                    updated = True
                catchup_needed.discard(channel)
        if updated:
            with lock:
                snapshot = dict(cursors)
            _persist_cursors(snapshot)

    def _run_catchup(*, session_id: str | None = None, from_hello: bool = False) -> None:
        with catchup_lock:
            if stop.is_set():
                return
            if from_hello:
                if session_id is not None and session_id == last_catchup_session[0]:
                    return
                last_catchup_session[0] = session_id
                initial_catchup_done.set()
                with lock:
                    catchup_needed.update(projects)
            else:
                if initial_catchup_done.is_set():
                    return
                last_catchup_session[0] = session_id
                initial_catchup_done.set()
            _catchup_channels()

    def _on_socket_message(sock_client, message, _raw_message=None) -> None:
        if isinstance(message, dict) and message.get("type") == "hello":
            _run_catchup(session_id=_client_session_id(sock_client), from_hello=True)

    def _on_socket_close(_code=None, _reason=None) -> None:
        with lock:
            catchup_needed.update(projects)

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
            msg_listeners = getattr(client, "message_listeners", None)
            if isinstance(msg_listeners, list):
                msg_listeners.append(_on_socket_message)
            close_listeners = getattr(client, "on_close_listeners", None)
            if isinstance(close_listeners, list):
                close_listeners.append(_on_socket_close)
            client.connect()
            if not stop.is_set():
                local.set_connected(True)
                _run_catchup(session_id=_client_session_id(client), from_hello=False)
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
