"""Rebuild web/public/data/mastery.json from data/crawl.sqlite every N minutes while the crawler runs.

Usage: .venv/Scripts/python analysis/watch.py [--every 20] [--min-samples 2000]
Stops when data/STOP_WATCH exists. Also mirrors the JSON into web/dist/data/ if a build exists.
"""
import argparse
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "crawl.sqlite"
OUT = ROOT / "web" / "public" / "data" / "mastery.json"
DIST = ROOT / "web" / "dist" / "data" / "mastery.json"
STOP = ROOT / "data" / "STOP_WATCH"


def usable_samples() -> int:
    if not DB.exists():
        return 0
    try:
        con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, timeout=30)
        n = con.execute("SELECT COUNT(*) FROM samples").fetchone()[0]
        con.close()
        return int(n)
    except sqlite3.Error:
        return 0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--every", type=float, default=20, help="minutes between rebuilds")
    ap.add_argument("--min-samples", type=int, default=2000)
    args = ap.parse_args()
    while not STOP.exists():
        n = usable_samples()
        stamp = datetime.now().strftime("%H:%M:%S")
        if n >= args.min_samples:
            r = subprocess.run([sys.executable, str(ROOT / "analysis" / "build_dataset.py"),
                                "--db", str(DB), "--out", str(OUT)], capture_output=True, text=True)
            ok = r.returncode == 0
            if ok and DIST.parent.exists():
                shutil.copyfile(OUT, DIST)
            print(f"[{stamp}] rebuild {'ok' if ok else 'FAILED'} with {n:,} samples", flush=True)
            if not ok:
                print(r.stderr[-2000:], flush=True)
        else:
            print(f"[{stamp}] waiting: {n:,} usable samples (< {args.min_samples})", flush=True)
        for _ in range(int(args.every * 60)):
            if STOP.exists():
                break
            time.sleep(1)


if __name__ == "__main__":
    main()
