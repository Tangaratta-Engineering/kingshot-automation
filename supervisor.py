"""Run the Kingshot bot live and call a read-only `claude -p` when it needs attention.

    .\\.venv\\Scripts\\python.exe supervisor.py

Triggers (checked every 20 s): the bot process exits, a task has failed twice in a row,
state.json has last_error set, or the log gains an ERROR/ALERT/Traceback line.
On a trigger it runs `claude -p` limited to Read/Grep/Glob (cannot tap, run commands or edit
anything) and saves the diagnosis to logs/diagnosis-<time>.txt. At most one diagnosis per hour.
The supervisor never restarts the bot; to stop it create the STOP file (or Ctrl+C).
Only one supervisor may run: it holds ksbot.supervisor.lock for its whole life, and a second one
refuses to start (exit code 4) without launching a bot. The bot itself queues on ksbot.lock.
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
sys.path.insert(0, str(ROOT))  # run as a script from anywhere: `ksbot` must be importable
from ksbot.lock import InstanceLock  # noqa: E402 - stdlib-only module

SUPERVISOR_LOCK = ROOT / "ksbot.supervisor.lock"
EXIT_ALREADY_RUNNING = 4
LOG = ROOT / "logs" / "ksbot.log"
STATE = ROOT / "state.json"
COOLDOWN = datetime.timedelta(hours=1)
BAD_LINE = re.compile(r"\b(ERROR|ALERT)\b|Traceback")

HEARTBEAT = datetime.timedelta(hours=4)
MAX_NOTIFY_CHARS = 1500  # one plain-ASCII report; long enough to carry the cause and the restart steps
SSH_TARGET = "hp-server"
NANOCLAW = (
    "export PATH=$HOME/.nvm/versions/node/v22.22.3/bin:$PATH; cd ~/projects/nanoclaw-2.0 && "
    "pnpm ncl tasks create --agent-group-id ag-1780097835594-go9vvs --name from-windows "
    '--process-after "$(date -u +%Y-%m-%dT%H:%M:00Z)" '
    '--prompt "George says: {msg} Reply in #general (destination general), not the DM."'
)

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


def keep_awake() -> None:
    """Stop Windows sleeping while this process lives (not a permanent setting)."""
    try:
        import ctypes

        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)  # CONTINUOUS|SYSTEM
    except Exception:  # noqa: BLE001 - non-Windows or blocked: carry on
        pass


def notify(msg: str) -> None:
    """Send a short plain-ASCII report to George's assistant (best effort, never raises)."""
    clean = re.sub(r"[^A-Za-z0-9 .,:;()/%+=_-]", " ", msg)
    clean = re.sub(r"\s+", " ", clean).strip()[:MAX_NOTIFY_CHARS]
    try:
        subprocess.run(["ssh", SSH_TARGET, NANOCLAW.format(msg="Kingshot bot: " + clean)],
                       capture_output=True, text=True, timeout=90)
    except Exception as e:  # noqa: BLE001
        print(f"[supervisor] could not notify assistant: {e}")


def _when(iso: str | None) -> str:
    """'15:04' for a time today, '12-07 15:04' for another day, '?' when unknown."""
    try:
        t = datetime.datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return "?"
    return t.strftime("%H:%M") if t.date() == datetime.date.today() else t.strftime("%m-%d %H:%M")


def status_line() -> str:
    """What the bot is keeping alive, in words a reader who has never seen the code can follow."""
    try:
        s = json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "state unreadable"
    bits = []
    for k, v in sorted((s.get("queue_end") or {}).items()):
        bits.append(f"building queue {int(k) + 1} finishes {_when(v)}")
    for name, v in (s.get("training_end") or {}).items():
        bits.append(f"{name} training finishes {_when(v)}")
    if s.get("research_end"):
        bits.append(f"tech research finishes {_when(s['research_end'])}")
    elif s.get("research_idle"):
        bits.append("no tech research running")
    bits.append(f"alliance auto-join expires {_when(s.get('auto_join_expiry'))}")
    results = ", ".join(f"{n} {r.get('last_result')}" for n, r in (s.get("tasks") or {}).items())
    if results:
        bits.append("last task results: " + results)
    return "; ".join(bits)


RESTART_STEPS = ("To resume: on the Windows PC, in the kingshot project folder, delete the file STOP if it "
                 "exists, then run .venv/Scripts/python.exe supervisor.py (it starts the bot live).")


def describe_exit(returncode: int, stop_present: bool, last_log_line: str, status: str) -> str:
    """The message sent when the bot exits. The reader (an assistant that has not seen this code)
    needs to know: was it deliberate, what is the bot, what is at stake, and how to resume."""
    what = ("The bot is the automation that plays Kingshot on the Windows PC; supervisor.py runs it "
            "and has also stopped, so nothing restarts it by itself.")
    if stop_present:
        return (f"Planned stop, not a fault: the STOP file was present, so the bot was stopped on purpose. "
                f"{what} {RESTART_STEPS} While it is down these lapse: {status}")
    return (f"Unexpected stop: the bot exited with code {returncode}. Last log line: {last_log_line}. "
            f"{what} {RESTART_STEPS} While it is down these lapse: {status}")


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
    lock = InstanceLock(SUPERVISOR_LOCK, "supervisor")
    if not lock.try_acquire():  # held until this process exits; the OS frees it if we die
        holder = lock.holder()
        print(f"[supervisor] another supervisor is already running "
              f"({holder.describe() if holder else 'holder unknown'}); not starting a second one "
              "and not launching a bot", file=sys.stderr)
        return EXIT_ALREADY_RUNNING
    (ROOT / "logs").mkdir(exist_ok=True)
    py = sys.executable
    keep_awake()
    proc = subprocess.Popen([py, "-m", "ksbot", "--live"], cwd=ROOT)
    print(f"[supervisor] bot started (pid {proc.pid}); STOP file or Ctrl+C to end")
    notify("started live under the supervisor. " + status_line())
    last_beat = datetime.datetime.now()
    last_diag = datetime.datetime.min
    log_pos = LOG.stat().st_size if LOG.exists() else 0
    try:
        while True:
            time.sleep(20)
            if datetime.datetime.now() - last_beat >= HEARTBEAT and proc.poll() is None:
                last_beat = datetime.datetime.now()
                notify("still running. " + status_line())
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
                last_line = (tail(1) or "").strip()[:200]
                stop_present = (ROOT / "STOP").exists() or "STOP file present" in tail(5)
                notify(describe_exit(proc.returncode, stop_present, last_line, status_line()))
                return proc.returncode or 0
    except KeyboardInterrupt:
        proc.terminate()
        notify("supervisor interrupted by Ctrl+C; bot stopped.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
