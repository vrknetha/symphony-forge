"""Run a Codex turn or chat request in the SDK's Python, away from Forge's own install.

Forge sends one JSON request after recording this driver's process id. The driver records the
app-server and thread ids with Forge before it acts, emits progress as JSON lines, and stops the
app-server if Forge closes stdin. A read, archive or attachment request runs no turn. A worker or
cold-read turn may assign its chat to the main checkout's Codex project after its first turn ends.
A turn Codex ends as failed because the model is at capacity is sent again, up to three times,
waiting twice as long each time, once Forge has the next turn on record as pending.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import threading
import time
from typing import Any

from openai_codex import ApprovalMode, Codex, Sandbox, api
from openai_codex.client import CodexClient
from openai_codex.errors import InvalidRequestError, JsonRpcError
from openai_codex._run import _final_assistant_response_from_items
from openai_codex.models import ItemCompletedNotification, TurnCompletedNotification, UnknownNotification
from openai_codex.types import ReasoningEffort

LOCK = threading.Lock()
ACTIVE_LOCK = threading.Lock()
ACTIVE_TURN: api.TurnHandle | None = None
START = 120  # the seconds Codex gets to start: Codex() waits on initialize with no timeout
STARTING = threading.Lock()  # end() never falls between the app-server starting and SERVER
SERVER: list[int] = []  # the app-server's process id once it has started, for end() on Windows
RECORDED = threading.Semaphore(0)  # a release per line Forge sends once it has recorded an id
# The fields of a hooks/list entry that say where the hook is and its state, not what it runs.
PLACE = {"key", "sourcePath", "source", "pluginId", "displayOrder", "enabled", "isManaged",
         "currentHash", "trustStatus", "environmentId"}
RETRIES = 3  # the times a turn Codex ends as at capacity is sent again, each wait twice the last
# ponytail: the tests' seam, like FORGE_CHECKS_WAIT
RETRY_WAIT = float(os.environ.get("FORGE_CODEX_RETRY_WAIT", "30"))


def emit(**line: Any) -> None:
    # The handler runs on the SDK's reader thread, so lines take turns.
    with LOCK:
        print(json.dumps(line), flush=True)


def overloaded(error: dict[str, Any]) -> bool:
    """Whether a failed turn's error says the model is at capacity, so the turn is worth another go."""
    return (error.get("codexErrorInfo") == "serverOverloaded" or
            re.search(r"at capacity|overloaded", error.get("message", ""), re.I) is not None)


def classify_billing(account: Any = None, auth_mode: Any = None) -> str:
    """Classify provider-reported billing into plan, api_key or unknown."""
    if isinstance(account, dict):
        kind = account.get("type")
        if kind == "chatgpt":
            return "plan"
        if kind == "apiKey":
            return "api_key"
    if isinstance(auth_mode, str):
        if auth_mode in ("chatgpt", "chatgptAuthTokens"):
            return "plan"
        if auth_mode == "apikey":
            return "api_key"
    return "unknown"


def decline(method: str, params: dict[str, Any] | None) -> dict[str, Any]:
    """Forge's answer to every request Codex sends in a read-only turn, known or unknown."""
    emit(declined=method)
    return {"decision": "decline"}


def accept(method: str, params: dict[str, Any] | None) -> dict[str, Any]:
    """Forge's answer to every request Codex sends in a full-access turn: no human is there to ask."""
    emit(accepted=method)
    return {"decision": "accept"}


class Client(CodexClient):
    """The SDK's client, which prints the app-server's id as soon as it starts, before Codex()
    waits on initialize, so Forge has it on record even when Codex never answers."""

    received_tier: str | None = None
    speed_thread: str = ""

    def _coerce_notification(self, method, params):
        if method == "thread/tokenUsage/updated" and isinstance(params, dict):
            thread, turn = params["threadId"], params["turnId"]
            # Resume reports the earlier turn's totals before this turn's notifications.
            # Rate-limit and compaction updates can repeat usage without a model response.
            self.usage_replayed.add(thread)
            self.usage_before_turn.setdefault((thread, turn), dict(self.usage_by_thread.get(thread, {})))
            reported = {key: count for key, count in params["tokenUsage"]["total"].items()
                        if type(count) is int}
            self.usage_by_thread[thread] = {**self.usage_by_thread.get(thread, {}), **reported}
        if method == "account/updated" and isinstance(params, dict):
            mode = params.get("authMode")
            if isinstance(mode, str):
                self.auth_mode = mode
                emit(billing=classify_billing(auth_mode=mode))
        # Settings receipts are thread-scoped, so the SDK's turn stream omits them.
        if (method == "thread/settings/updated" and isinstance(params, dict)
                and self.speed_thread and params.get("threadId") == self.speed_thread):
            settings = params.get("threadSettings")
            if isinstance(settings, dict) and "serviceTier" in settings:
                value = settings["serviceTier"]
                self.received_tier = ((value or "default")
                                      if value is None or isinstance(value, str) and value else None)
        return super()._coerce_notification(method, params)

    def start(self) -> None:
        self.usage_by_thread = {}
        self.usage_before_turn = {}
        self.usage_replayed = set()
        self.auth_mode = None
        with STARTING:
            super().start()
            SERVER.append(self._proc.pid)
        emit(pid=self._proc.pid)
        RECORDED.acquire()

    def close(self) -> None:
        if os.name == "nt" and self._proc is not None:
            # The SDK stops only the .cmd launcher; stop its app-server child first.
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(self._proc.pid)],
                           capture_output=True)
        super().close()


# ponytail: Codex() makes its client from this module global and takes no other; SDK_PIN keeps it.
api.CodexClient = Client


def end() -> None:
    """End this driver and everything it started: the process group Forge made for it."""
    with STARTING:
        if os.name == "nt":  # no group to end: end the app-server's process tree
            for pid in SERVER:
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True)
        else:
            os.killpg(0, signal.SIGTERM)
        os._exit(1)


def watch() -> None:
    """Handle acknowledgements and notes until Forge closes stdin."""
    for line in sys.stdin:
        if line == "recorded\n":
            RECORDED.release()
            continue
        with ACTIVE_LOCK:
            turn = ACTIVE_TURN
        if turn is None:
            emit(steered=None, reason="Codex has no active turn to receive the note.")
            continue
        try:
            response = turn.steer(json.loads(line)["note"])
            emit(steered=response.turn_id)
        except JsonRpcError as error:
            emit(steered=None, reason=error.message)
        except Exception as error:
            emit(unconfirmed=True, reason=str(error) or "Codex could not confirm delivery.")
    end()


def late() -> None:
    emit(refused="start")
    end()


def main() -> int:
    global ACTIVE_TURN
    emit(driver=os.getpid())  # Forge records this process, as it now runs, before it sends a request
    request = json.loads(sys.stdin.readline())
    sandbox = Sandbox(request["sandbox"])
    threading.Thread(target=watch, daemon=True).start()
    timer = threading.Timer(START, late)
    timer.daemon = True
    timer.start()
    codex = Codex()  # starts `codex app-server`; a failed start stops it again
    timer.cancel()
    try:
        client = getattr(codex, "_client", None)
        # ponytail: Codex() takes no handler and its default accepts commands and file changes, so
        # Forge swaps the private one. SDK_PIN keeps it where this looks; a moved one refuses here.
        if not hasattr(client, "_approval_handler"):
            emit(refused="handler")
            return 3
        client._approval_handler = accept if sandbox is Sandbox.full_access else decline
        if request.get("archive"):
            codex.thread_archive(request["thread"])
            emit(archived=True)
            return 0
        if request.get("attach"):
            try:
                client._request_raw("thread/attachment/add", {
                    "threadId": request["thread"], "attachmentType": "pull_request",
                    "identityKey": json.dumps(request["identity"]),
                    "payload": request["payload"]})
                emit(attached=True)
            except Exception as error:
                emit(attachment_failed=str(error))
            return 0
        if request.get("read"):  # after a crash: how the turns Forge never saw end, ended
            try:
                thread = client.thread_read(request["thread"], include_turns=True).thread
                turns = thread.turns
                begun = thread.git_info.sha if thread.git_info else None
            except InvalidRequestError as error:
                # Only Codex saying it has no such conversation means it reports no status. Its
                # other failures, such as history it can't load, name the id too but prove
                # nothing, so they end this with no read line and Forge refuses.
                if error.message != f"thread not loaded: {request['thread']}":
                    raise
                turns = []
                begun = None
            emit(read=[[turn.id, turn.status.value] for turn in turns], start=begun)
            return 0
        # The SDK exposes only deny_all and auto_review. Worker requests go to
        # Forge's accepting handler at the protocol boundary below instead.
        settings = {"approval_mode": ApprovalMode.deny_all, "sandbox": sandbox,
                    "cwd": request["cwd"], "config": request["config"] or None}
        if request.get("kind") in ("Build", "Fix", "Lite"):
            # Count the full context even when the user's Codex settings exclude the prefix.
            settings["config"] = {**(settings["config"] or {}),
                                  "model_auto_compact_token_limit": 120_000,
                                  "model_auto_compact_token_limit_scope": "total"}
        # Codex skips a project hook it doesn't trust, and any change to one un-trusts it. Forge
        # trusts its own hooks for this thread by their current hash (decision 0102) and starts
        # nothing while any other project hook waits for the user's review.
        state = {}
        for entry in client._request_raw("hooks/list", {"cwds": [request["cwd"]]})["data"]:
            for hook in entry["hooks"]:
                if hook["source"] != "project" or hook["trustStatus"] in ("trusted", "managed"):
                    continue
                # The whole definition, every field but where and how Codex found it, so a field
                # Forge doesn't know (or a changed timeout) makes the hook not Forge's.
                if {key: value for key, value in hook.items()
                        if key not in PLACE} not in request["hooks"]:
                    emit(refused="hook", hook=f'{hook["eventName"]} hook "{hook.get("command")}"',
                         path=hook["sourcePath"])
                    return 3
                state[hook["key"]] = {"trusted_hash": hook["currentHash"]}
        if state:  # nested: a hook's key holds dots, which a dotted override would split
            settings["config"] = {**(settings["config"] or {}), "hooks": {"state": state}}
        resume_config = dict(settings["config"] or {})
        configured_effort = resume_config.pop("model_reasoning_effort", None)
        turn_effort = ReasoningEffort(configured_effort) if configured_effort is not None else None
        resume_settings = {**settings, "config": resume_config or None}
        # The SDK's high-level Thread discards these settings; null effort follows the model.
        request_raw = client._request_raw
        account = None
        try:
            account = request_raw("account/read", {"refreshToken": False}).get("account")
        except Exception:
            account = None
        emit(billing=classify_billing(account=account, auth_mode=client.auth_mode))
        tier = "default"  # The protocol's standard-speed override also clears inherited Fast.
        selection = {}
        resumed_had_turns = False
        outer_attempt = 0

        def selected_request(method, params=None):
            nonlocal tier, selection, resumed_had_turns
            if sandbox is Sandbox.full_access and method in ("thread/start", "thread/resume", "turn/start"):
                params = {**params, "approvalPolicy": "on-request", "approvalsReviewer": "user"}
            if method == "turn/start":
                client.speed_thread = params["threadId"]
                # Persist the tier too, so Codex reports its effective settings back.
                if client.received_tier != tier:
                    client.received_tier = None
                params = {**params, "serviceTier": tier, "serviceTierForTurn": tier}
            for attempt in range(RETRIES + 1):
                if method == "turn/start":
                    emit(attempt_start=True, is_retry=(outer_attempt > 0 or attempt > 0),
                         model=selection.get("model"))
                try:
                    response = request_raw(method, params)
                    break
                except JsonRpcError as error:
                    # A rejected start has no turn stream or completion to drive the retry below.
                    if (method != "turn/start" or attempt == RETRIES
                            or not overloaded({"message": error.message})):
                        if method == "turn/start":
                            emit(attempt_failed=error.message)
                        raise
                    emit(attempt_failed=error.message)
                    wait = RETRY_WAIT * 2 ** attempt
                    emit(retry=wait, attempt=attempt + 2, of=RETRIES + 1)
                    RECORDED.acquire()
                    time.sleep(wait)
            if method in ("thread/start", "thread/resume"):
                if method == "thread/resume":
                    resumed_had_turns = bool((response.get("thread") or {}).get("turns"))
                effort, cursor = response.get("reasoningEffort"), None
                while effort is None or request.get("fast"):
                    page = request_raw("model/list", {"includeHidden": True, "cursor": cursor})
                    model = next((model for model in page["data"]
                                  if model["model"] == response["model"]), None)
                    if model is not None:
                        effort = effort or model["defaultReasoningEffort"]
                        if request.get("fast"):
                            tier = next((entry["id"] for entry in model.get("serviceTiers") or []
                                         if entry.get("name") == "Fast" or entry["id"] == "priority"),
                                        "default")
                        break
                    cursor = page.get("nextCursor")
                    if not cursor:
                        break
                selection = {"model": response["model"], "effort": effort, "tier": tier,
                             "fast_wanted": bool(request.get("fast"))}
                # An unchanged tier may produce no settings notification on the next turn.
                if "serviceTier" in response and (response["serviceTier"] or "default") == tier:
                    client.received_tier = response["serviceTier"] or "default"
                emit(selection=selection)
            return response
        client._request_raw = selected_request
        resumed = None
        if request.get("thread"):
            try:
                resumed = codex.thread_resume(request["thread"], **resume_settings)
            except JsonRpcError as error:
                reason = error.message
                if "already has an active writer" in reason:
                    time.sleep(2)
                    try:
                        resumed = codex.thread_resume(request["thread"], **resume_settings)
                    except JsonRpcError as retry_error:
                        reason = retry_error.message
                if resumed is None:
                    if "already has an active writer" in reason:
                        emit(fresh="another program holds the earlier conversation")
                    elif reason == (f"session {request['thread']} is archived. Run "
                                  f"`codex unarchive {request['thread']}` to unarchive it first."):
                        emit(fresh="the earlier Codex conversation was archived")
                    else:
                        if reason not in (f"no rollout found for {request['thread']}",
                                          f"no rollout found for thread id {request['thread']}",
                                          f"thread not found: {request['thread']}",
                                          f"thread not loaded: {request['thread']}"):
                            raise
                        emit(fresh=f"Codex couldn't resume its conversation: {reason}")
        if request.get("same_thread") and resumed is None:
            return 1
        ephemeral = request.get("ephemeral", False)
        thread = resumed or codex.thread_start(**settings, ephemeral=True if ephemeral else None)
        emit(thread=thread.id, continued=resumed is not None)
        RECORDED.acquire()
        if resumed is None and not ephemeral:
            thread.set_name(request["name"])
        prompt = (request["prompt"] if resumed is not None else
                  request.get("fresh_prompt", request["prompt"]))
        baseline_verified = (
            resumed is None or thread.id in client.usage_replayed or not resumed_had_turns
        )
        for attempt in range(RETRIES + 1):
            outer_attempt = attempt
            if attempt > 0 and thread.id in client.usage_replayed:
                baseline_verified = True
            helper_baselines = {tid: dict(usage) for tid, usage in client.usage_by_thread.items()
                                if tid != thread.id}
            helpers: dict[str, dict[str, Any]] = {}
            turn = thread.turn(prompt, approval_mode=ApprovalMode.deny_all, sandbox=sandbox,
                               effort=turn_effort)
            with ACTIVE_LOCK:
                ACTIVE_TURN = turn
            if turn_effort is not None and selection["effort"] != turn_effort.value:
                selection["effort"] = turn_effort.value
                emit(selection=selection)
            emit(turn=turn.id, requested_tier=tier, tier=client.received_tier,
                 model=selection["model"], fast_wanted=selection["fast_wanted"])
            items, busy, completed = [], False, False
            for event in turn.stream():
                payload = event.payload
                # warnings=False: the SDK's own models warn about their own union and enum fields.
                params = (payload.params if isinstance(payload, UnknownNotification) else
                          payload.model_dump(mode="json", by_alias=True, exclude_none=True,
                                             warnings=False))
                if event.method == "thread/tokenUsage/updated":
                    if baseline_verified:
                        before = client.usage_before_turn[(thread.id, turn.id)]
                        total = client.usage_by_thread.get(thread.id, {})
                        if any(type(count) is int and count < before.get(key, 0)
                               for key, count in total.items()):
                            baseline_verified = False
                        else:
                            emit(usage={key: count - before.get(key, 0)
                                        for key, count in total.items()
                                        if type(count) is int})
                    continue
                if event.method in ("item/started", "item/completed"):
                    item_obj = params.get("item") or {}
                    item_type = item_obj.get("type")
                    if item_type == "collabAgentToolCall":
                        hids = [tid for tid in [*(item_obj.get("receiverThreadIds") or []),
                                                *(item_obj.get("agentsStates") or {}).keys()]
                                if isinstance(tid, str) and tid and tid != thread.id]
                    elif item_type == "subAgentActivity":
                        hid = item_obj.get("agentThreadId")
                        hids = [hid] if isinstance(hid, str) and hid and hid != thread.id else []
                    else:
                        hids = []
                    for hid in hids:
                        info = helpers.setdefault(hid, {})
                        if isinstance(item_obj.get("model"), str) and item_obj["model"]:
                            info["model"] = item_obj["model"]
                        if type(item_obj.get("startedAtMs")) is int:
                            info.setdefault("started_at_ms", item_obj["startedAtMs"])
                        if type(item_obj.get("completedAtMs")) is int:
                            info["completed_at_ms"] = item_obj["completedAtMs"]
                        status_val = item_obj.get("status") or item_obj.get("kind")
                        if isinstance(status_val, str):
                            info["status"] = status_val
                emit(event=event.method, params=params)
                if isinstance(payload, ItemCompletedNotification):
                    items.append(payload.item)
                elif isinstance(payload, TurnCompletedNotification):
                    completed = True
                    with ACTIVE_LOCK:
                        ACTIVE_TURN = None
                    error = payload.turn.error
                    busy = payload.turn.status.value == "failed" and overloaded(
                        params["turn"].get("error") or {})
                    emit(speed={**selection, "turn": turn.id, "requested_tier": tier,
                                "tier": client.received_tier})
                    # The same final text as the SDK's TurnResult.final_response.
                    emit(status=payload.turn.status.value, error=error and error.message,
                         text=_final_assistant_response_from_items(items))
            for hid, info in helpers.items():
                current = client.usage_by_thread.get(hid)
                before = helper_baselines.get(hid, {})
                delta = None
                if current:
                    if all(count >= before.get(key, 0) for key, count in current.items()):
                        delta = {key: count - before.get(key, 0) for key, count in current.items()}
                    helper_baselines[hid] = dict(current)
                duration = None
                if (type(info.get("started_at_ms")) is int
                        and type(info.get("completed_at_ms")) is int
                        and info["completed_at_ms"] >= info["started_at_ms"]):
                    duration = round((info["completed_at_ms"] - info["started_at_ms"]) / 1000.0, 3)
                raw_status = info.get("status")
                helper_status = (raw_status if raw_status in ("completed", "failed", "interrupted")
                                 else "completed" if completed else "interrupted")
                emit(helper={"thread_id": hid, "model": info.get("model"), "usage": delta,
                             "status": helper_status, "duration_seconds": duration})
            if not completed:
                return 1
            if attempt == 0 and not ephemeral:
                # Drain turn events before another request so live progress cannot wait on it.
                try:
                    matches = set()
                    cursor = None
                    root = Path(request["root"]).resolve()
                    while True:
                        page = client._request_raw("project/list", {"cursor": cursor} if cursor else {})
                        for project in page["data"]:
                            if (not isinstance(project, dict) or not isinstance(project.get("id"), str)
                                    or not project["id"] or not isinstance(project.get("roots"), list)):
                                continue
                            for path in project["roots"]:
                                path = path.get("path") if isinstance(path, dict) else path
                                if isinstance(path, str) and path and Path(path).resolve() == root:
                                    matches.add(project["id"])
                                    break
                        cursor = page.get("nextCursor")
                        if not cursor:
                            break
                    if len(matches) == 1:
                        project_id = next(iter(matches))
                        client._request_raw("thread/metadata/update", {
                            "threadId": thread.id, "projectId": project_id})
                        emit(project=project_id)
                    else:
                        emit(project_skipped="no matching project" if not matches else
                             "several matching projects")
                except Exception as error:
                    emit(project_skipped=f"Codex could not update the chat project: {error}. "
                         "Check Codex and try again")
            if not busy or attempt == RETRIES:
                break
            wait = RETRY_WAIT * 2 ** attempt
            emit(retry=wait, attempt=attempt + 2, of=RETRIES + 1)
            RECORDED.acquire()  # the next turn is on record as pending before it starts
            time.sleep(wait)
        return 0
    finally:
        with ACTIVE_LOCK:
            ACTIVE_TURN = None
        codex.close()


if __name__ == "__main__":
    sys.exit(main())
