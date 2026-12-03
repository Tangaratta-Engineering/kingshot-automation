"""Run the Kingshot bot live and call a read-only `claude -p` when it needs attention.

    .\\.venv\\Scripts\\python.exe supervisor.py

Triggers (checked every 20 s): the bot process exits, a task has failed twice in a row,
state.json has last_error set, or the log gains an ERROR/ALERT/Traceback line.
On a trigger it runs `claude -p` limited to Read/Grep/Glob (cannot tap, run commands or edit
anything) and saves the diagnosis to logs/diagnosis-<time>.txt. At most one diagnosis per hour.
The supervisor never restarts the bot; to stop it create the STOP file (or Ctrl+C).
"""
import datetime
import json
import pathlib
import re
import shutil
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).parent
LOG = ROOT / "logs" / "ksbot.log"
STATE = ROOT / "state.json"
COOLDOWN = datetime.timedelta(hours=1)
BAD_LINE = re.compile(r"\b(ERROR|ALERT)\b|Traceback")

PROMPT = """You are diagnosing the Kingshot bot in {root}. Trigger: {reason}.
Read-only investigation: read README.md, PLAN.md, logs/ksbot.log (last ~100 lines), state.json and the newest images in logs/shots/.
Say what went wrong, whether the game or the bot is at fault, whether the account is at risk (any gem spend or an unexpected tap), and what the user should do next. Under 200 words. Do not suggest running anything that taps unless it is a plain restart of supervisor.py.

Last log lines:
{tail}
"""


def tail(n: int = 60) -> str:
    try:
        return "\n".join(LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-n:])
    except OSError:
        return "(no log)"


def state_trigger() -> str | None:
    try:
        s = json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if s.get("last_error"):
        return f"state.last_error = {s['last_error']}"
    for name, rec in (s.get("tasks") or {}).items():
        if rec.get("consecutive_failures", 0) >= 2:
            return f"task {name} failed {rec['consecutive_failures']} times in a row"
    return None


def diagnose(reason: str) -> None:
    claude = shutil.which("claude")
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    out = ROOT / "logs" / f"diagnosis-{stamp}.txt"
    if not claude:
        out.write_text(f"trigger: {reason}\n(claude CLI not found)\n\n{tail()}", encoding="utf-8")
        print(f"[supervisor] {reason}; claude not found, log tail saved to {out}")
        return
    prompt = PROMPT.format(root=ROOT, reason=reason, tail=tail())
    try:
        res = subprocess.run(
            [claude, "-p", prompt, "--allowedTools", "Read", "Grep", "Glob", "--max-turns", "8"],
            cwd=ROOT, capture_output=True, text=True, timeout=300,
        )
        text = res.stdout.strip() or res.stderr.strip()
    except Exception as e:  # noqa: BLE001
        text = f"claude -p failed: {e}"
    out.write_text(f"trigger: {reason}\n\n{text}\n", encoding="utf-8")
    print(f"[supervisor] diagnosis saved: {out}")


def main() -> int:
    (ROOT / "logs").mkdir(exist_ok=True)
    py = sys.executable
    proc = subprocess.Popen([py, "-m", "ksbot", "--live"], cwd=ROOT)
    print(f"[supervisor] bot started (pid {proc.pid}); STOP file or Ctrl+C to end")
    last_diag = datetime.datetime.min
    log_pos = LOG.stat().st_size if LOG.exists() else 0
    try:
        while True:
            time.sleep(20)
            reason = None
            if proc.poll() is not None:
                reason = f"bot exited with code {proc.returncode}"
            if reason is None:
                if LOG.exists() and LOG.stat().st_size > log_pos:
                    with open(LOG, "r", encoding="utf-8", errors="replace") as f:
                        f.seek(log_pos)
                        new = f.read()
                        log_pos = f.tell()
                    bad = [l for l in new.splitlines() if BAD_LINE.search(l)]
                    if bad:
                        reason = f"log: {bad[0][:200]}"
                reason = reason or state_trigger()
            if reason and datetime.datetime.now() - last_diag >= COOLDOWN:
                last_diag = datetime.datetime.now()
                print(f"[supervisor] trigger: {reason}")
                diagnose(reason)
            if proc.poll() is not None:
                print("[supervisor] bot has exited; supervisor ending (no auto-restart)")
                return proc.returncode or 0
    except KeyboardInterrupt:
        proc.terminate()
        return 130


if __name__ == "__main__":
    sys.exit(main())
