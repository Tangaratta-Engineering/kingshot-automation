"""Build the city panorama (city/panorama.png). Run it with the bot stopped, on the plain city
screen:

    python tools/map_city.py            dry-run: logs what it would do, moves nothing
    python tools/map_city.py --live     really drags the town view

It takes the same cross-process tap lock as the bot, so it waits for a running bot to finish a
cycle, and the STOP file stops it. Output goes to the folder given by --out (default city/).
"""
from __future__ import annotations

import argparse
import logging
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--live", action="store_true", help="really drag the view (default is dry-run)")
    p.add_argument("--config", default=str(ROOT / "config.yml"))
    p.add_argument("--out", default=str(ROOT / "city"))
    p.add_argument("--step", type=int, default=300, help="px per drag (100-380)")
    args = p.parse_args(argv)

    from ksbot import citymap_capture, lock as locking
    from ksbot.citymap import Panorama
    from ksbot.config import load_config
    from ksbot.device import AdbDevice, TapGate
    from ksbot.navigation import DryRunStop, NavigationError
    from ksbot.safety import Budget
    from ksbot.state import State
    from ksbot.tasks.base import Context
    import time
    from datetime import datetime

    config = load_config(Path(args.config))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    log = logging.getLogger("map_city")
    device = AdbDevice(config.adb.path, config.adb.serial)
    device.connect()
    budget = Budget(400, 2000, max_swipes_per_cycle=300)  # one long sweep; STOP still ends it
    gate = TapGate(device, live=args.live, stop_file=config.stop_file, budget=budget,
                   gem_check=None, shots_dir=config.shots_dir, rng=random.Random(), logger=log)
    ctx = Context(device=device, gate=gate, config=config, state=State(), log=log, live=args.live,
                  now=datetime.now, sleep=time.sleep, rng=random.Random())
    lk = locking.InstanceLock(config.lock_path, "live" if args.live else "dry-run")
    outcome, _ = locking.acquire_waiting(
        lk, timeout_seconds=config.scheduling.lock_wait_minutes * 60,
        stop=lambda: config.stop_file.exists(), log=log.info)
    if outcome != locking.ACQUIRED:
        print(f"could not take the tap lock ({outcome}); is the bot running a long cycle?")
        return 4
    try:
        pano = Panorama()
        try:
            n = citymap_capture.sweep(ctx, pano, step=args.step)
        except DryRunStop as e:
            print(e)
            return 0
        except NavigationError as e:
            print(f"sweep stopped: {e}")
            if pano.canvas is not None:  # never overwrite a good panorama with half a town
                pano.save(Path(args.out) / "partial")
                print(f"partial panorama kept in {Path(args.out) / 'partial'}; {args.out} is unchanged")
            return 1
        pano.save(Path(args.out))
        h, w = pano.canvas.shape[:2]
        print(f"saved {w}x{h} panorama to {args.out} from {n} frames")
        return 0
    finally:
        lk.release()


if __name__ == "__main__":
    sys.exit(main())
