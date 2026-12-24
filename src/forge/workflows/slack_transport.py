"""Receive Slack Socket Mode events on one connection per person."""
from collections import OrderedDict
from decimal import Decimal, InvalidOperation
import json
import logging
import os
from pathlib import Path
import signal
import threading
from threading import Event, Lock, Thread
import time

from slack_sdk import WebClient
from slack_sdk.socket_mode import SocketModeClient
from slack_sdk.socket_mode.response import SocketModeResponse

from forge.adapters import slack_files
from forge.state import slack_format, slack_inbox, slack_platform
from forge.workflows import ask_tool, slack_post

HISTORY_CATCHUP_LIMIT = 100
CONFIG_POLL_INTERVAL = 0.25


def _file_stamp(path: Path) -> tuple[int, int, int] | None:
    try:
        info = path.stat()
    except OSError:
        return None
    return (info.st_ino, info.st_mtime_ns, info.st_size)


def _watched_stamps(
    directory: Path, project_paths: tuple[str, ...],
) -> tuple[tuple[str, tuple[int, int, int] | None], ...]:
    paths = [directory / "slack.toml", *(Path(p) / "forge.toml" for p in project_paths)]
    return tuple((str(p), _file_stamp(p)) for p in paths)


def _build_routing_state(
    cfg: dict,
    auto_bot_user: str | None,
    discovered_people: dict[str, dict[str, str]] | None = None,
) -> dict:
    projects, channel_tokens, channel_main, session_checkouts = slack_format.channel_routing(cfg)
    user_id = cfg["user_id"]
    fallback_bots = dict(cfg["bots"])
    fallback_people = dict(cfg.get("people") or {})
    project_auth: dict[str, dict] = {}
    channel_projects: dict[str, list[str]] = {}
    for project_path, project in cfg["projects"].items():
        ch = project["channel"]
        channel_projects.setdefault(ch, []).append(project_path)
        proj_bots = dict(project["bots"]) if isinstance(project.get("bots"), dict) else fallback_bots
        explicit_people = dict(project["people"]) if isinstance(project.get("people"), dict) else fallback_people
        proj_people = slack_post.merge_discovered_people(
            explicit_people, (discovered_people or {}).get(ch),
        )
        proj_people_uids = set(proj_people.values())
        project_auth[project_path] = {
            "owners": proj_bots,
            "people_uids": proj_people_uids,
            "humans": {user_id, *proj_bots.values(), *proj_people_uids},
            "other_bot_owners": {owner for owner in proj_bots.values() if owner != user_id},
            "deliver": project.get("deliver", "addressed"),
            "primary": project["sessions"][0],
        }
    eff_bot_user = cfg.get("bot_user_id") or auto_bot_user
    targets = {user_id, eff_bot_user} if eff_bot_user else {user_id}
    return {
        "projects": projects,
        "channel_tokens": channel_tokens,
        "channel_main": channel_main,
        "session_checkouts": session_checkouts,
        "project_auth": project_auth,
        "channel_projects": channel_projects,
        "targets": targets,
        "eff_bot_user": eff_bot_user,
        "project_paths": tuple(cfg["projects"].keys()),
    }


def _cursor_file(directory: Path, user: str) -> Path:
    return slack_inbox.pid_file(directory, user).with_name(f"cursor-{user}.json")


def _read_cursors(path: Path) -> dict[str, str]:
    if slack_platform.lstat_if_exists(path) is None:
        return {}
    with slack_platform.open_private_read(path, binary=True) as stream:
        try:
            raw = json.load(stream)
        except ValueError:
            return {}
    if not isinstance(raw, dict):
        return {}
    return {
        ch: ts for ch, ts in raw.items()
        if isinstance(ch, str) and ch and isinstance(ts, str) and ts
    }


def _write_cursors(path: Path, cursors: dict[str, str]) -> None:
    slack_inbox.write_private_text(path, ".cursor", json.dumps(cursors, indent=2, sort_keys=True) + "\n")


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
    init_projects, _, _, _ = slack_format.channel_routing(config)
    seen = OrderedDict()
    seen_ts: OrderedDict[tuple[str, str], None] = OrderedDict()
    outcomes: OrderedDict[tuple[str, str], dict] = OrderedDict()
    dropped_unlisted = [0]
    lock = Lock()
    reload_lock = Lock()
    catchup_lock = Lock()
    catchup_needed: set[str] = set(init_projects)
    live_high_water: dict[str, tuple[int, str]] = {}
    conn_gen = [0]
    last_seen_session: list[str | None] = [None]
    initial_catchup_started = [False]
    connect_ts = [f"{time.time():.6f}"]
    logger = logging.getLogger("forge.slack")
    cursor_path = _cursor_file(directory, user)
    delivered_path = cursor_path.with_name(f"delivered-{user}.json")
    try:
        cursors = _read_cursors(cursor_path)
    except (OSError, ValueError):
        cursors = {}
        logger.warning("Could not read Slack cursor file; starting with empty catch-up cursors.")
    startup_cursors: dict[str, Decimal] = {
        ch: parsed
        for ch, ts in cursors.items()
        if (parsed := _parse_ts(ts)) is not None
    }
    outstanding_seen: dict[str, dict[str, str]] = {}
    if slack_platform.lstat_if_exists(delivered_path) is not None:
        try:
            with slack_platform.open_private_read(delivered_path, binary=True) as stream:
                raw_delivered = json.load(stream)
        except (OSError, ValueError):
            raw_delivered = {}
            logger.warning("Could not read Slack delivered-wake file; starting with empty dedup cache.")
        if isinstance(raw_delivered, dict):
            for ch, entries in raw_delivered.items():
                if ch not in init_projects or not isinstance(entries, dict):
                    continue
                floor = startup_cursors.get(ch)
                kept: dict[str, str] = {}
                for ts, ev_id in entries.items():
                    parsed = _parse_ts(ts) if isinstance(ts, str) else None
                    if parsed is None or (floor is not None and parsed <= floor):
                        continue
                    kept[ts] = ev_id if isinstance(ev_id, str) else ""
                    seen_ts[(ch, ts)] = None
                    if isinstance(ev_id, str) and ev_id:
                        seen[ev_id] = None
                if kept:
                    outstanding_seen[ch] = kept
    sdk_log = logging.Logger("forge.slack.sdk")
    sdk_log.disabled = True
    stop = Event()
    web_client = WebClient(token=config["bot_token"], logger=sdk_log)
    react_client = slack_post.reaction_client(config["bot_token"])
    auto_bot_user: str | None = None
    if not config.get("bot_user_id"):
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
            auto_bot_user = resolved
    discovered_people: dict[str, dict[str, str]] = {}
    scope_tip_logged: set[str] = set()

    def _discover_channels(channels) -> None:
        for ch in channels:
            if ch in discovered_people:
                continue
            people_map, _bots, tip = slack_post.discover_channel_roster(web_client, ch)
            discovered_people[ch] = people_map
            if tip and ch not in scope_tip_logged:
                scope_tip_logged.add(ch)
                logger.warning("%s", tip)

    _discover_channels(init_projects)
    routing = [_build_routing_state(config, auto_bot_user, discovered_people)]
    last_stamps = [_watched_stamps(directory, routing[0]["project_paths"])]

    def _maybe_reload_config() -> None:
        with reload_lock:
            stamps = _watched_stamps(directory, routing[0]["project_paths"])
            if stamps == last_stamps[0]:
                return
            last_stamps[0] = stamps
            try:
                reloaded = slack_format.config(directory)
            except (ValueError, OSError) as err:
                detail = slack_format._sanitize_log_text(str(err), config)
                logger.warning(
                    "Ignoring invalid Slack config reload (%s); keeping previous active routing.",
                    detail,
                )
                return
            if reloaded["user_id"] != user or reloaded["team_id"] != config["team_id"]:
                logger.warning(
                    "Ignoring Slack config reload because user_id or team_id changed; "
                    "restart forge-slack listen to apply.",
                )
                return
            if reloaded["app_token"] != config["app_token"] or reloaded["bot_token"] != config["bot_token"]:
                logger.warning(
                    "Slack token changed on disk; restart forge-slack listen to reconnect with new tokens. "
                    "Applying updated routing rules.",
                )
            _discover_channels(proj["channel"] for proj in reloaded["projects"].values())
            new_rt = _build_routing_state(reloaded, auto_bot_user, discovered_people)
            routing[0] = new_rt
            last_stamps[0] = _watched_stamps(directory, new_rt["project_paths"])
            local.update_routing(new_rt["projects"], new_rt["session_checkouts"])
            logger.info("Reloaded Slack configuration.")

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
            _write_cursors(cursor_path, snapshot)
        except (OSError, ValueError):
            logger.warning("Could not save Slack cursor file.")

    def _persist_delivered(snapshot: dict[str, dict[str, str]]) -> None:
        if not snapshot and not delivered_path.exists():
            return
        try:
            slack_inbox.write_private_text(
                delivered_path, ".delivered", json.dumps(snapshot, indent=2, sort_keys=True) + "\n",
            )
        except (OSError, ValueError):
            logger.warning("Could not save Slack delivered-wake file.")

    def _prune_outstanding_locked(channel: str, cutoff_ts: str | None) -> bool:
        cutoff = _parse_ts(cutoff_ts) if cutoff_ts is not None else None
        entries = outstanding_seen.get(channel)
        if cutoff is None or not entries:
            return False
        remaining = {
            ts: ev_id for ts, ev_id in entries.items()
            if (p := _parse_ts(ts)) is not None and p > cutoff
        }
        if len(remaining) == len(entries):
            return False
        if remaining:
            outstanding_seen[channel] = remaining
        else:
            outstanding_seen.pop(channel, None)
        return True

    def _record_live_ts(channel: str, ts: str, event_id: str) -> None:
        parsed = _parse_ts(ts)
        if parsed is None:
            return
        cursor_snapshot = None
        delivered_snapshot = None
        with lock:
            cur_gen = conn_gen[0]
            prev_hw = live_high_water.get(channel)
            prev_ts = prev_hw[1] if prev_hw is not None and prev_hw[0] == cur_gen else None
            live_high_water[channel] = (cur_gen, _newer_ts(prev_ts, ts) or ts)
            if channel in catchup_needed:
                if (channel, ts) in seen_ts:
                    ch_seen = outstanding_seen.setdefault(channel, {})
                    if ch_seen.get(ts) != event_id:
                        ch_seen[ts] = event_id
                        while len(ch_seen) > 4096:
                            ch_seen.pop(next(iter(ch_seen)))
                        delivered_snapshot = {c: dict(v) for c, v in outstanding_seen.items() if v}
            else:
                current = cursors.get(channel)
                current_parsed = _parse_ts(current) if current is not None else None
                if current_parsed is None or parsed > current_parsed:
                    cursors[channel] = ts
                    cursor_snapshot = dict(cursors)
                    if _prune_outstanding_locked(channel, ts):
                        delivered_snapshot = {c: dict(v) for c, v in outstanding_seen.items() if v}
        if cursor_snapshot is not None:
            _persist_cursors(cursor_snapshot)
        if delivered_snapshot is not None:
            _persist_delivered(delivered_snapshot)

    def _dropped_unlisted_count() -> int:
        with lock:
            return dropped_unlisted[0]

    local = slack_inbox.LocalInbox(
        directory, user, routing[0]["projects"],
        session_checkouts=routing[0]["session_checkouts"],
        on_delivered=lambda ch, ts: _resolve_delivery(ch, ts, delivered=True),
        on_failed=lambda ch, ts: _resolve_delivery(ch, ts, delivered=False),
        on_before_request=_maybe_reload_config,
        status_extra=lambda: {"dropped_unlisted_mentions": _dropped_unlisted_count()},
    )
    for pending in local.pending_receipts():
        p_ch, p_ts, p_id = pending.get("channel"), pending.get("ts"), pending.get("event_id")
        if isinstance(p_id, str) and p_id:
            seen[p_id] = None
        if isinstance(p_ch, str) and p_ch and isinstance(p_ts, str) and p_ts:
            p_key = (p_ch, p_ts)
            seen_ts[p_key] = None
            if pending.get("via") == "channel_all":
                continue
            state = outcomes.get(p_key)
            if state is None:
                outcomes[p_key] = {"remaining": 1, "delivered": False, "reacted": False, "warned": True}
            else:
                state["remaining"] += 1

    def _process_message(message: dict, event_id: str, *, from_history: bool = False) -> None:
        rt = routing[0]
        channel = message.get("channel")
        if (message.get("type") != "message" or channel not in rt["projects"]
                or message.get("subtype") not in (None, "bot_message", "file_share", "thread_broadcast")):
            return
        text, timestamp = message.get("text"), message.get("ts")
        parsed_ts = _parse_ts(timestamp) if isinstance(timestamp, str) and timestamp else None
        startup_floor = startup_cursors.get(channel)
        if parsed_ts is not None and startup_floor is not None and parsed_ts <= startup_floor:
            return
        try:
            _route_message(message, channel, text, timestamp, event_id, rt)
        finally:
            if not from_history and isinstance(timestamp, str) and timestamp:
                _record_live_ts(channel, timestamp, event_id)

    def _route_message(
        message: dict,
        channel: str,
        text: object,
        timestamp: object,
        event_id: str,
        rt: dict,
    ) -> None:
        raw_thread = message.get("thread_ts")
        if raw_thread is None:
            thread = timestamp
            is_thread_reply = False
        else:
            thread = raw_thread
            is_thread_reply = isinstance(raw_thread, str) and bool(raw_thread) and raw_thread != timestamp
        is_file_share = message.get("subtype") == "file_share"
        has_files = isinstance(message.get("files"), list) and any(
            isinstance(item, dict) for item in message["files"]
        )
        if text is None and (is_file_share or has_files):
            text = ""
        if not all(isinstance(value, str) and value for value in (timestamp, event_id, thread)):
            return
        if not isinstance(text, str) or (not text and not (is_file_share or has_files)):
            return
        is_bot = bool(message.get("bot_id") or message.get("subtype") == "bot_message")
        ts_key = (channel, timestamp)

        def _record_event_once(*, init_reactions: int = 0, count_unlisted: bool = False) -> bool:
            with lock:
                if event_id in seen or ts_key in seen_ts:
                    return False
                seen[event_id] = None
                # shortcut: recent IDs only, expand if Slack retries outlive this window.
                if len(seen) > 4096:
                    seen.popitem(last=False)
                seen_ts[ts_key] = None
                if len(seen_ts) > 4096:
                    seen_ts.popitem(last=False)
                if init_reactions:
                    outcomes[ts_key] = {"remaining": init_reactions, "delivered": False, "reacted": False, "warned": False}
                    if len(outcomes) > 4096:
                        outcomes.popitem(last=False)
                if count_unlisted:
                    dropped_unlisted[0] += 1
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
        dropped_partial: str | None = None
        deliveries: list[tuple[str, str | None, bool, bool, str]] | None = None
        configured = rt["projects"][channel]
        session_checkouts = rt["session_checkouts"]
        project_auth = rt["project_auth"]
        ch_projects = rt["channel_projects"].get(channel, ())
        targets = rt["targets"]
        eff_bot_user = rt.get("eff_bot_user")
        channel_main = rt["channel_main"]
        channel_tokens = rt["channel_tokens"]

        def _mentions_bot(msg_text: str) -> bool:
            return bool(eff_bot_user) and any(
                m.group(1) == eff_bot_user for m in slack_format.HUMAN_MENTION.finditer(msg_text)
            )

        def _routable_bot(msg_text: str) -> bool:
            return slack_format.mentions_routable_bot(
                msg_text, eff_bot_user, channel_main[channel], channel_tokens[channel],
            )

        def _warn_unlisted(sender_label: str, where: str) -> None:
            logger.warning("Dropped bot mention on channel %s from unlisted %s. Add under %s.", channel, sender_label, where)

        def _drop_unlisted(sender_label: str, where: str, *, untrack_auth: set[str] | None = None) -> None:
            if not _record_event_once(count_unlisted=True):
                return
            if untrack_auth is not None:
                tracked = local.tracked_thread_session(channel, thread)
                if tracked is not None and session_checkouts.get((channel, tracked)) in untrack_auth:
                    local.untrack_thread(channel, thread)
            _warn_unlisted(sender_label, where)

        def _ordinary_deliveries(eligible: set[str], tracked_name: str | None, *, owner_of, skip_bot_self: bool):
            tracked_proj = session_checkouts.get((channel, tracked_name)) if (is_thread_reply and tracked_name) else None
            return slack_format.ordinary_deliveries(
                eligible, project_auth, tracked_name=tracked_name, tracked_proj=tracked_proj,
                owner_of=owner_of, user=user, sender_session=sender_session, skip_bot_self=skip_bot_self,
            )

        def _clear_tracked_if_authorized(authorized: set[str]) -> None:
            tracked = local.tracked_thread_session(channel, thread)
            if tracked is not None and session_checkouts.get((channel, tracked)) in authorized:
                _clear_tracked_once()

        def _can_mark_ambiguous(authorized: set[str]) -> bool:
            tracked = local.tracked_thread_session(channel, thread)
            return tracked is None or session_checkouts.get((channel, tracked)) in authorized

        if is_bot:
            bot_id = message.get("bot_id")
            bot_owners = {
                p: o for p in ch_projects
                if (o := project_auth[p]["owners"].get(bot_id))
            }
            if not bot_owners:
                env = slack_format.parse_bot_envelope(text)
                if env is not None and env[0] is not None:
                    hits_bot = (
                        slack_format.bot_recipients_hit_unlisted(
                            env[0], eff_bot_user, channel_main[channel], channel_tokens[channel],
                        )
                        or (channel_main[channel] is not None and _mentions_bot(env[3]))
                    )
                else:
                    hits_bot = _routable_bot(text)
                if hits_bot:
                    _drop_unlisted(f"bot {bot_id or 'unknown'}", "[bots]/[slack.bots]")
                return
            lines = text.splitlines()
            if not lines and not (is_thread_reply and (is_file_share or has_files)):
                return
            envelope = slack_format.parse_bot_envelope(text) if lines else None
            if envelope is None:
                first_line = lines[0].strip() if lines else ""
                unaddr_origin = slack_format.BOT_FROM_PREFIX.match(first_line) if lines else None
                is_malformed_envelope = bool(
                    lines and (
                        slack_format.BOT_MALFORMED_ENVELOPE.match(first_line)
                        or (
                            len(lines) >= 2
                            and first_line.startswith(("<@", "forge-all"))
                            and slack_format.BOT_FROM.match(lines[1].strip())
                        )
                    )
                )
                if not is_malformed_envelope and any(
                    match.group(1) in targets for match in slack_format.HUMAN_MENTION.finditer(text)
                ):
                    if unaddr_origin:
                        orig_user, orig_session, first_body = unaddr_origin.groups()
                        tail = "\n".join(lines[1:])
                        unaddr_body = (
                            f"{first_body}\n{tail}"
                            if first_body and tail
                            else (first_body or tail)
                        )
                        inline_projects = {
                            p for p, o in bot_owners.items() if o == orig_user and o != user
                        }
                    else:
                        orig_session = None
                        unaddr_body = text
                        inline_projects = {p for p, o in bot_owners.items() if o != user}
                    main_target = channel_main[channel]
                    if (main_target is not None
                            and session_checkouts.get((channel, main_target)) in inline_projects):
                        sender = bot_owners[session_checkouts[(channel, main_target)]]
                        sender_session = orig_session
                        body = unaddr_body
                        sessions = [main_target]
                        track_explicit = True
                    else:
                        if (_mentions_bot(text) and main_target is not None
                                and session_checkouts.get((channel, main_target)) not in bot_owners):
                            _drop_unlisted(f"bot {bot_id}", "[bots]/[slack.bots]")
                        return
                else:
                    if is_malformed_envelope or slack_format.starts_with_address(text):
                        return
                    parsed_origin = slack_format.extract_unaddressed_bot_origin(text, message.get("blocks"))
                    if parsed_origin is None:
                        return
                    origin_user, sender_session, body = parsed_origin
                    eligible = (
                        {p for p, o in bot_owners.items() if o == origin_user}
                        if origin_user is not None
                        else set(bot_owners)
                    )
                    if not eligible:
                        return
                    tracked = local.tracked_thread_session(channel, thread) if is_thread_reply else None
                    deliveries = _ordinary_deliveries(
                        eligible, tracked, owner_of=bot_owners.__getitem__, skip_bot_self=True,
                    )
                    if not deliveries:
                        return
                    sender = deliveries[0][4]
                    sessions = [d[0] for d in deliveries]
            else:
                recipients, from_user, sender_session, body = envelope
                authorized_projects = {p for p, o in bot_owners.items() if o == from_user}
                if not authorized_projects:
                    return
                sender = from_user
                if recipients is None:
                    is_broadcast = True
                    sessions = [
                        name for name in configured
                        if session_checkouts.get((channel, name)) in authorized_projects
                    ]
                else:
                    matched_targets = [(t, s) for t, s in recipients if t in targets]
                    if matched_targets:
                        sessions = []
                        for _target, sess_token in matched_targets:
                            if sess_token is None:
                                resolved = channel_main[channel]
                            else:
                                resolved = channel_tokens[channel].get(sess_token)
                            if (resolved is not None
                                    and session_checkouts.get((channel, resolved)) in authorized_projects
                                    and resolved not in sessions):
                                sessions.append(resolved)
                        has_unlisted_bot = slack_format.bot_recipients_hit_unlisted(
                            matched_targets, eff_bot_user, channel_main[channel], channel_tokens[channel],
                            session_checkouts=session_checkouts, channel=channel,
                            authorized_projects=authorized_projects,
                        )
                        if not sessions:
                            untrack_auth = (
                                authorized_projects
                                if (sender != user or any(s is not None for _, s in matched_targets))
                                else None
                            )
                            if has_unlisted_bot:
                                _drop_unlisted(f"bot {bot_id}", "[bots]/[slack.bots]", untrack_auth=untrack_auth)
                            elif untrack_auth is not None:
                                _clear_tracked_if_authorized(untrack_auth)
                            return
                        if has_unlisted_bot:
                            dropped_partial = f"bot {bot_id}"
                        track_explicit = True
                    elif (sender != user
                            and any(match.group(1) in targets for match in slack_format.HUMAN_MENTION.finditer(body))):
                        main_target = channel_main[channel]
                        if (main_target is None
                                or session_checkouts.get((channel, main_target)) not in authorized_projects):
                            if main_target is not None and _mentions_bot(body):
                                _drop_unlisted(f"bot {bot_id}", "[bots]/[slack.bots]", untrack_auth=authorized_projects)
                            else:
                                _clear_tracked_if_authorized(authorized_projects)
                            return
                        sessions = [main_target]
                        track_explicit = True
                    else:
                        first_target, first_session = recipients[0]
                        sender_proj = session_checkouts.get((channel, sender_session))
                        reply_auth = (
                            project_auth.get(sender_proj)
                            if sender_proj in authorized_projects
                            else None
                        )
                        is_human_reply = (
                            len(recipients) == 1
                            and sender == user
                            and first_session is None
                            and reply_auth is not None
                            and first_target not in reply_auth["other_bot_owners"]
                            and first_target in reply_auth["people_uids"]
                            and slack_format.parse_kind(body, default="ask")[0] != "handoff"
                        )
                        if not is_human_reply:
                            _clear_tracked_if_authorized(authorized_projects)
                        return
            sessions = [name for name in sessions if not (sender == user and name == sender_session)]
            if deliveries is not None:
                deliveries = [d for d in deliveries if not (d[4] == user and d[0] == sender_session)]
                sessions = [d[0] for d in deliveries]
            if not sessions:
                if dropped_partial:
                    _drop_unlisted(dropped_partial, "[bots]/[slack.bots]")
                elif is_broadcast and _can_mark_ambiguous(authorized_projects):
                    _mark_ambiguous_once()
                return
        else:
            sender = message.get("user")
            sender_session = None
            if not sender:
                return
            authorized_projects = {
                p for p in ch_projects if sender in project_auth[p]["humans"]
            }
            if not authorized_projects:
                if _routable_bot(text):
                    _drop_unlisted(f"user {sender}", "[people]/[slack.people]")
                return
            is_builtin, broadcast_body = slack_format.match_builtin_broadcast(text)
            address = slack_format.HUMAN_ADDRESS.match(text)
            if (address and address.group(1) is None) or is_builtin:
                is_broadcast = True
                body = text[address.end():] if (address and address.group(1) is None) else broadcast_body
                sessions = [
                    name for name in configured
                    if session_checkouts.get((channel, name)) in authorized_projects
                ]
            elif address:
                body = text[address.end():]
                target, session = address.groups()
                if target not in targets:
                    if any(match.group(1) in targets for match in slack_format.HUMAN_MENTION.finditer(text)):
                        main_target = channel_main[channel]
                        if (main_target is None
                                or session_checkouts.get((channel, main_target)) not in authorized_projects):
                            if main_target is not None and _mentions_bot(text):
                                _drop_unlisted(f"user {sender}", "[people]/[slack.people]", untrack_auth=authorized_projects)
                            else:
                                _clear_tracked_if_authorized(authorized_projects)
                            return
                        body = text
                        sessions = [main_target]
                        track_explicit = True
                    else:
                        _clear_tracked_if_authorized(authorized_projects)
                        return
                else:
                    if session is None:
                        main_target = channel_main[channel]
                        if main_target is None:
                            _clear_tracked_if_authorized(authorized_projects)
                            return
                        candidate_sessions = [main_target]
                    else:
                        resolved = channel_tokens[channel].get(session)
                        if resolved is None:
                            _clear_tracked_if_authorized(authorized_projects)
                            return
                        candidate_sessions = [resolved]
                    sessions = [
                        name for name in candidate_sessions
                        if session_checkouts.get((channel, name)) in authorized_projects
                    ]
                    if not sessions:
                        if target == eff_bot_user:
                            _drop_unlisted(f"user {sender}", "[people]/[slack.people]")
                        return
                    track_explicit = True
            else:
                has_mention = any(match.group(1) in targets for match in slack_format.HUMAN_MENTION.finditer(text))
                starts_addr = slack_format.starts_with_address(text)
                tracked = (
                    local.tracked_thread_session(channel, thread)
                    if is_thread_reply and not starts_addr
                    else None
                )
                if has_mention:
                    if tracked is not None and session_checkouts.get((channel, tracked)) in authorized_projects:
                        body = text
                        sessions = [tracked]
                        via = "thread_follow"
                    else:
                        main_target = channel_main[channel]
                        if (main_target is None
                                or session_checkouts.get((channel, main_target)) not in authorized_projects):
                            if main_target is not None and _mentions_bot(text):
                                _drop_unlisted(f"user {sender}", "[people]/[slack.people]")
                            return
                        body = text
                        sessions = [main_target]
                        track_explicit = True
                elif starts_addr:
                    return
                else:
                    body = text
                    deliveries = _ordinary_deliveries(
                        authorized_projects, tracked, owner_of=lambda _p: sender, skip_bot_self=False,
                    )
                    if not deliveries:
                        return
                    sessions = [d[0] for d in deliveries]
        if deliveries is None:
            deliveries = [(name, via, not is_broadcast, True, sender) for name in sessions]
        tracked_reactions = sum(1 for d in deliveries if d[3])
        if not _record_event_once(init_reactions=tracked_reactions, count_unlisted=bool(dropped_partial)):
            return
        if dropped_partial:
            _warn_unlisted(dropped_partial, "[bots]/[slack.bots]")
        if is_broadcast:
            if _can_mark_ambiguous(authorized_projects):
                local.mark_thread_ambiguous(channel, thread)
        elif track_explicit and len(sessions) == 1:
            prev_session = local.tracked_thread_session(channel, thread)
            if prev_session is not None and prev_session != sessions[0]:
                local.untrack_thread(channel, thread, session=prev_session)
        expected_checkouts = {name: session_checkouts.get((channel, name)) for name in sessions}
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
        if has_files or is_file_share:
            try:
                attachments, attachment_tip, saw_missing_scope = slack_files.process_message_files(
                    message,
                    directory=directory,
                    bot_token=config["bot_token"],
                    web_client=web_client,
                    logger=logger,
                )
            except Exception:
                attachments, attachment_tip, saw_missing_scope = None, None, False
                logger.warning("Could not process Slack file attachments for a message.")
            if saw_missing_scope or attachment_tip:
                should_log_tip = False
                with lock:
                    if "__files_read__" not in scope_tip_logged:
                        scope_tip_logged.add("__files_read__")
                        should_log_tip = True
                if should_log_tip:
                    logger.warning("%s", slack_files.MISSING_SCOPE_TIP)
            if attachments is not None:
                receipt["attachments"] = attachments
            elif attachment_tip is not None:
                receipt["attachment_tip"] = attachment_tip
            _maybe_reload_config()
        for name, item_via, buffer_unarmed, react, item_sender in deliveries:
            item_receipt = {**receipt, "sender": item_sender}
            if item_via is not None:
                item_receipt["via"] = item_via
            else:
                item_receipt.pop("via", None)
            status, codex_thread = local.deliver(
                channel, name, item_receipt,
                buffer_unarmed=buffer_unarmed,
                expected_checkout=expected_checkouts.get(name),
            )
            checkout = expected_checkouts.get(name)
            if (not is_bot and item_sender == user and not is_broadcast and checkout
                    and status in ("delivered", "buffered", "queued_unresumed")):
                ask_tool.record_slack_message(Path(checkout), item_receipt, thread_item=(local.tracked_thread_item(channel, thread) or "") if is_thread_reply else "")
            if track_explicit and len(sessions) == 1 and status in (
                "delivered", "buffered", "overflow",
                "unregistered_buffered", "unregistered_overflow",
            ):
                local.track_thread(channel, thread, name, explicit=True)
            if not react:
                continue
            if status == "delivered":
                _resolve_delivery(channel, timestamp, delivered=True)
            elif status == "checkout_changed":
                logger.warning(
                    "Skipped Slack message delivery for session %s because its configured "
                    "project checkout changed during processing.",
                    name,
                )
                _resolve_delivery(channel, timestamp, delivered=False)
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
        _maybe_reload_config()
        _process_message(message, event_id, from_history=False)

    def _catchup_channels(pass_gen: int) -> None:
        history_fn = getattr(web_client, "conversations_history", None)
        if not callable(history_fn):
            with lock:
                if conn_gen[0] == pass_gen:
                    catchup_needed.clear()
            return
        updated = False
        delivered_changed = False
        for channel in list(routing[0]["projects"]):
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
                    with lock:
                        if cursors.get(channel) is None:
                            cursors[channel] = connect_ts[0]
                            updated = True
                    continue
                if hasattr(response, "get") and not response.get("ok", True):
                    code = response.get("error")
                    detail = f" ({code})" if isinstance(code, str) and code else ""
                    logger.warning(
                        "Slack history catch-up failed for channel %s%s.", channel, detail,
                    )
                    with lock:
                        if cursors.get(channel) is None:
                            cursors[channel] = connect_ts[0]
                            updated = True
                    continue
                raw_messages = response.get("messages") if hasattr(response, "get") else None
                if not isinstance(raw_messages, list):
                    with lock:
                        if cursors.get(channel) is None:
                            cursors[channel] = connect_ts[0]
                            updated = True
                    continue
                baseline = "0"
                for msg in raw_messages:
                    if isinstance(msg, dict) and isinstance(msg.get("ts"), str):
                        baseline = _newer_ts(baseline, msg["ts"]) or baseline
                with lock:
                    if conn_gen[0] == pass_gen:
                        hw = live_high_water.get(channel)
                        hw_ts = hw[1] if hw is not None and hw[0] == pass_gen else None
                        target_ts = _newer_ts(baseline, hw_ts) or baseline
                        cursors[channel] = target_ts
                        catchup_needed.discard(channel)
                        if _prune_outstanding_locked(channel, target_ts):
                            delivered_changed = True
                    else:
                        cursors[channel] = baseline
                updated = True
                continue
            by_ts: dict[str, tuple[Decimal, dict]] = {}
            page_cursor: str | None = None
            page_latest: str | None = None
            seen_page_cursors: set[str] = set()
            seen_latest: set[Decimal] = set()
            failed = False
            while True:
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
                elif page_latest is not None:
                    call_kwargs["latest"] = page_latest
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
                latest_bound = _parse_ts(page_latest) if page_latest is not None else None
                page_min_parsed: Decimal | None = None
                page_min_ts: str | None = None
                for msg in raw_messages:
                    if not isinstance(msg, dict):
                        continue
                    msg_ts = msg.get("ts")
                    parsed = _parse_ts(msg_ts) if isinstance(msg_ts, str) else None
                    if parsed is None or parsed <= cursor_parsed:
                        continue
                    if latest_bound is not None and parsed >= latest_bound:
                        continue
                    by_ts.setdefault(msg_ts, (parsed, msg))
                    if page_min_parsed is None or parsed < page_min_parsed:
                        page_min_parsed = parsed
                        page_min_ts = msg_ts
                has_more = bool(response.get("has_more")) if hasattr(response, "get") else False
                if not has_more:
                    break
                meta = response.get("response_metadata") if hasattr(response, "get") else None
                next_cursor = meta.get("next_cursor") if isinstance(meta, dict) else None
                if isinstance(next_cursor, str) and next_cursor and next_cursor not in seen_page_cursors:
                    seen_page_cursors.add(next_cursor)
                    page_cursor = next_cursor
                    page_latest = None
                    continue
                if (page_min_parsed is not None and page_min_ts is not None
                        and page_min_parsed > cursor_parsed and page_min_parsed not in seen_latest):
                    seen_latest.add(page_min_parsed)
                    page_cursor = None
                    page_latest = page_min_ts
                    continue
                logger.warning(
                    "Slack history catch-up stopped early for channel %s (incomplete pagination).",
                    channel,
                )
                failed = True
                break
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
                if conn_gen[0] == pass_gen:
                    hw = live_high_water.get(channel)
                    hw_ts = hw[1] if hw is not None and hw[0] == pass_gen else None
                    target_ts = _newer_ts(max_history_ts, hw_ts) or max_history_ts
                    catchup_needed.discard(channel)
                else:
                    target_ts = max_history_ts
                if target_ts is not None and cursors.get(channel) != target_ts:
                    cursors[channel] = target_ts
                    updated = True
                if _prune_outstanding_locked(channel, target_ts):
                    delivered_changed = True
        if updated:
            with lock:
                snapshot = dict(cursors)
            _persist_cursors(snapshot)
        if delivered_changed:
            with lock:
                deliv_snapshot = {c: dict(v) for c, v in outstanding_seen.items() if v}
            _persist_delivered(deliv_snapshot)

    def _run_catchup(*, session_id: str | None = None, from_hello: bool = False) -> None:
        with lock:
            if stop.is_set():
                return
            if from_hello:
                if initial_catchup_started[0] and session_id is not None and session_id == last_seen_session[0]:
                    return
                initial_catchup_started[0] = True
                last_seen_session[0] = session_id
                conn_gen[0] += 1
                catchup_needed.update(routing[0]["projects"])
                live_high_water.clear()
                pass_gen = conn_gen[0]
            else:
                if initial_catchup_started[0]:
                    return
                initial_catchup_started[0] = True
                last_seen_session[0] = session_id
                pass_gen = conn_gen[0]
        with catchup_lock:
            if stop.is_set():
                return
            with lock:
                if conn_gen[0] != pass_gen:
                    return
            _catchup_channels(pass_gen)

    def _on_socket_message(sock_client, message, _raw_message=None) -> None:
        if isinstance(message, dict) and message.get("type") == "hello":
            _run_catchup(session_id=_client_session_id(sock_client), from_hello=True)

    def _on_socket_close(_code=None, _reason=None) -> None:
        with lock:
            conn_gen[0] += 1
            catchup_needed.update(routing[0]["projects"])
            live_high_water.clear()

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

        previous_handlers: list[tuple[int, object]] = []
        if threading.current_thread() is threading.main_thread():
            for sig_name in ("SIGTERM", "SIGBREAK"):
                sig = getattr(signal, sig_name, None)
                if sig is not None:
                    previous_handlers.append((sig, signal.signal(sig, _handle_sigterm)))
        close_error: Exception | None = None
        try:
            client.socket_mode_request_listeners.append(event)
            msg_listeners = getattr(client, "message_listeners", None)
            if isinstance(msg_listeners, list):
                msg_listeners.append(_on_socket_message)
            close_listeners = getattr(client, "on_close_listeners", None)
            if isinstance(close_listeners, list):
                close_listeners.append(_on_socket_close)
            connect_ts[0] = f"{time.time():.6f}"
            client.connect()
            if not stop.is_set():
                local.set_connected(True)
                _run_catchup(session_id=_client_session_id(client), from_hello=False)
                while not stop.wait(CONFIG_POLL_INTERVAL):
                    _maybe_reload_config()
        except Exception:
            raise ValueError("Slack Socket Mode failed. Check the app token and the connection.") from None
        finally:
            local.set_connected(False)
            stop.set()
            for sig, prev in previous_handlers:
                signal.signal(sig, prev)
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
