"""Run one Node executor script and read its answer. One copy, so a fix here reaches every chain that uses it.

The script tells its steps on stderr as `@@P {json}` lines and answers with one JSON line on stdout. A
script that never answers is stopped together with everything it started, and its outcome counts as
unknown: a transaction may already be out."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import threading

from . import backlog
from .execution import child_env, final_result, unknown

NOT_STARTED = {"ok": False, "error": "Node gagal dijalankan", "stage": "prepare", "sent": False, "retryable": True}


def _tell(on_step, line: str) -> None:
    s = line.strip()
    if not on_step or not s or (s.startswith("{") and s.endswith("}")):
        return
    if s.startswith("@@P "):
        try:
            ev = json.loads(s[4:])
            on_step(str(ev.get("msg") or ev.get("stage") or s[4:]), hash_=ev.get("hash"), ok=ev.get("ok"))
            return
        except Exception:
            pass
    on_step(s)


def run(cmd: list[str], env: dict, timeout: int = 300, on_step=None) -> dict:
    try:
        proc = subprocess.Popen(cmd, start_new_session=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, env=child_env(env))
    except OSError:
        return dict(NOT_STARTED)
    heard = backlog.tap(os.path.basename(cmd[1]) if len(cmd) > 1 else cmd[0])
    out: list[str] = []

    def read_out():
        for ln in proc.stdout:
            out.append(ln)
            heard.line(ln, err=False)
            _tell(on_step, ln)

    def read_err():
        for ln in proc.stderr:
            heard.line(ln)
            _tell(on_step, ln)

    readers = [threading.Thread(target=f, daemon=True) for f in (read_out, read_err)]
    for t in readers:
        t.start()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()
        heard.done(proc.returncode, "".join(out), timed_out=True)
        return unknown("timeout")
    finally:
        for t in readers:
            t.join(timeout=5)
        for p in (proc.stdout, proc.stderr):
            try:
                p.close()
            except OSError:
                pass
    stdout = "".join(out)
    heard.done(proc.returncode, stdout)
    return final_result(stdout, proc.returncode)
