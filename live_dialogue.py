"""Keep chat tool answers inside a voice turn and record how each turn went.

Real-time voice waits for a tool result before Yui can speak. A query that waits on the
official site for many seconds leaves the player in silence and can collide with the
next sentence. Read-only queries therefore answer within a short budget: if the data is
not ready, the tool says so at once, the lookup keeps running, and the same question a
moment later is answered from the finished result.
"""

from __future__ import annotations

import asyncio
import functools
import json
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

READ_ONLY_BUDGET_SECONDS = 6.0
FINISHED_RESULT_SECONDS = 90.0
# A player turn this recent means Yui is probably still answering; hold automatic cues.
FLOOR_SECONDS = 10.0
SLOW_SECONDS = 5.0
RECENT_TURNS = 6

STILL_WORKING = {
    "status": "still_working",
    "message": "资料还在查。先用已知的内容简短回答，结果查好后玩家再问一次就能直接给出。",
    "answer_guide": "先简短回答已知部分，告诉玩家几秒后再问一次。不要编造还没查到的数值。",
}


@dataclass
class Turn:
    tool: str
    started: float
    seconds: float | None = None
    status: str = "running"


def _request_key(tool: str, arguments: dict, fields: frozenset[str]) -> str:
    # Only the tool's own parameters identify a question; the host may add call metadata.
    question = {key: value for key, value in arguments.items() if key in fields}
    try:
        return tool + json.dumps(question, ensure_ascii=False, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return ""


class LiveDialogue:
    def __init__(self, *, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self.turns: deque[Turn] = deque(maxlen=RECENT_TURNS)
        self.total = 0
        self.slow = 0
        self.deferred = 0
        self.last_heard: float | None = None
        self._pending: dict[str, asyncio.Task] = {}
        self._finished: dict[str, tuple[float, Any]] = {}

    def wrap(self, tool: str, handler: Callable[..., Awaitable[Any]], *, budget: float | None = None,
             parameters: dict | None = None):
        """Record each call; with a budget, answer in time and finish the lookup in the background."""

        fields = frozenset((parameters or {}).get("properties", {}))

        async def call(**arguments):
            turn = self._start(tool)
            status = "ok"
            try:
                if budget is None:
                    result = await handler(**arguments)
                else:
                    result = await self._within_budget(tool, handler, arguments, budget, fields)
                if isinstance(result, dict) and isinstance(result.get("status"), str):
                    status = result["status"]
                return result
            except Exception:
                status = "error"
                raise
            finally:
                self._finish(turn, status)

        # Keep the handler's signature visible to the host and to the tool contract tests.
        return functools.wraps(handler)(call)

    async def _within_budget(self, tool: str, handler, arguments: dict, budget: float, fields: frozenset[str]):
        key = _request_key(tool, arguments, fields)
        now = self.clock()
        self._finished = {k: v for k, v in self._finished.items() if now - v[0] < FINISHED_RESULT_SECONDS}
        if key and key in self._finished:
            return self._finished.pop(key)[1]
        task = self._pending.get(key) if key else None
        if task is None:
            task = asyncio.ensure_future(handler(**arguments))
            if key:
                self._pending[key] = task
                task.add_done_callback(lambda done, key=key: self._keep(key, done))
        done, _ = await asyncio.wait({task}, timeout=budget)
        if task in done:
            if key:
                self._finished.pop(key, None)
            return task.result()
        return dict(STILL_WORKING)

    def _keep(self, key: str, task: asyncio.Task) -> None:
        if self._pending.get(key) is task:
            del self._pending[key]
        if task.cancelled() or task.exception() is not None:
            return
        self._finished[key] = (self.clock(), task.result())

    def _start(self, tool: str) -> Turn:
        now = self.clock()
        self.last_heard = now
        self.total += 1
        turn = Turn(tool, now)
        self.turns.append(turn)
        return turn

    def _finish(self, turn: Turn, status: str) -> None:
        turn.seconds = round(self.clock() - turn.started, 1)
        turn.status = status
        if turn.seconds >= SLOW_SECONDS or status == "still_working":
            self.slow += 1

    def player_recently_spoke(self, now: float) -> bool:
        running = any(turn.seconds is None for turn in self.turns)
        return running or (self.last_heard is not None and now - self.last_heard < FLOOR_SECONDS)

    def note_deferred(self) -> None:
        self.deferred += 1

    def view(self, now: float) -> dict:
        finished = [turn for turn in self.turns if turn.seconds is not None]
        return {
            "turns": self.total,
            "in_progress": sum(turn.seconds is None for turn in self.turns),
            "last_tool_call_seconds_ago": None if self.last_heard is None else round(now - self.last_heard),
            "last_reply_seconds": finished[-1].seconds if finished else None,
            "slow_turns": self.slow,
            "deferred_watch_cues": self.deferred,
            "recent": [
                {"tool": turn.tool, "seconds": turn.seconds, "status": turn.status} for turn in list(self.turns)[-3:]
            ],
        }
