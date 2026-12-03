"""Read-only helper for Kingshot running in BlueStacks. It never taps or types.

  python kingshot.py status        connection, screen size, is the game installed
  python kingshot.py shot [name]   save a screenshot and print the text on it
"""
import datetime
import pathlib
import subprocess
import sys

ADB = r"C:\Program Files\BlueStacks_nxt\HD-Adb.exe"
SERIAL = "127.0.0.1:5575"
PACKAGE = "com.run.tower.defense"
SHOTS = pathlib.Path(__file__).parent / "screenshots"


def adb(*args, binary=False):
    result = subprocess.run(
        [ADB, *args], capture_output=True, timeout=30, check=False
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.decode(errors="replace").strip() or "adb failed")
    return result.stdout if binary else result.stdout.decode(errors="replace").strip()


def device(*args, binary=False):
    return adb("-s", SERIAL, *args, binary=binary)


def connect():
    adb("connect", SERIAL)
    if device("get-state") != "device":
        raise RuntimeError("BlueStacks is not reachable; is it running with ADB on?")


def status():
    print("connected:", SERIAL)
    print(device("shell", "wm", "size"))
    installed = f"package:{PACKAGE}" in device("shell", "pm", "list", "packages", PACKAGE).split()
    print("Kingshot installed:", installed)


def shot(name):
    SHOTS.mkdir(exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = SHOTS / f"{stamp}-{name}.png"
    path.write_bytes(device("exec-out", "screencap", "-p", binary=True))
    print(path)

    from rapidocr_onnxruntime import RapidOCR

    found, _ = RapidOCR()(str(path))
    for box, text, score in found or []:
        x, y = (int(v) for v in box[0])
        print(f"{x:4d},{y:4d}  {float(score):.2f}  {text}")


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else "status"
    if command not in ("status", "shot"):
        sys.exit(__doc__)
    connect()
    if command == "status":
        status()
    else:
        shot(sys.argv[2] if len(sys.argv) > 2 else "screen")
