"""engine_probe.py <model id> '<params json>' [more params json ...] [--out DIR] [--uploads DIR] [--floor 0.3] [--settings JSON]: run jobs on the real
engine and GPU under a memory watchdog (docs/STATUS.md lesson 2), for measuring a new model's seconds and peak GB.

The jobs run one after another in ONE child process (so the second is warm); this process watches it twice a second,
kills it when the Mac's available memory falls under --floor of RAM (30 %), and records the child's peak physical footprint
(what Activity Monitor shows, GPU buffers included) per job; every progress line shows the footprint at that moment. Models are read from the app's own models folder;
results go to --out (default: <data>/probes/<date>), never into the app's outputs or its job history. --settings
overrides app settings for the run only, e.g. '{"image_precision": "8"}' (nothing is written to the settings file).
  uv run python scripts/engine_probe.py z-image '{"prompt": "a red fox", "width": 1024, "height": 1024}'
"""

import json
import subprocess
import sys
import time
from pathlib import Path

FLOOR = 0.30  # of RAM that must stay available


def child(model_id: str, jobs: list[dict], out: str, uploads: str | None, settings: dict) -> None:
    import atelier  # noqa: F401  (sets HF_HUB_CACHE before huggingface_hub is imported)
    from atelier import config, engines
    from atelier.jobs import Job
    from atelier.models import BY_ID

    config.OUTPUTS = Path(out)
    if settings:
        real = config.settings
        config.settings = lambda: real() | settings
    if uploads:
        config.UPLOADS = Path(uploads)
    import psutil

    from atelier.engines.memory import _footprint

    me = psutil.Process()
    model = BY_ID[model_id]
    engine = engines.get(model.engine)
    for n, params in enumerate(jobs):
        job = Job(kind=model.kind, model=model_id, params=dict(params))
        print(f"JOB {n} start", flush=True)
        start = time.time()

        def progress(fraction, stage="", start=start):
            print(f"  {time.time() - start:6.1f}s {fraction:4.2f} {_footprint(me) / 2**30:5.1f} GB  {stage}", flush=True)

        paths = engines.on_own_thread(model.engine, engine.run, job, model, progress)
        print(f"JOB {n} done {time.time() - start:.1f}s {json.dumps([str(p) for p in paths])} {json.dumps({k: v for k, v in job.params.items() if k in ('seed', 'width', 'height', 'frames', 'low_memory')})}", flush=True)
    engines.unload_all()


def main() -> None:
    import psutil

    import atelier  # noqa: F401
    from atelier import config
    from atelier.engines.memory import _footprint

    args = sys.argv[1:]
    out = Path(args.pop(args.index("--out") + 1)) if "--out" in args else config.HOME / "probes" / time.strftime("%Y-%m-%d")
    uploads = args.pop(args.index("--uploads") + 1) if "--uploads" in args else None
    settings = args.pop(args.index("--settings") + 1) if "--settings" in args else "{}"
    floor = float(args.pop(args.index("--floor") + 1)) if "--floor" in args else FLOOR
    args = [a for a in args if a not in ("--out", "--uploads", "--floor", "--settings")]
    out.mkdir(parents=True, exist_ok=True)
    total = psutil.virtual_memory().total
    print(f"available {psutil.virtual_memory().available / 2**30:.0f} of {total / 2**30:.0f} GB; kill under {floor * total / 2**30:.0f} GB; results in {out}", flush=True)
    if psutil.virtual_memory().available < (floor + 0.1) * total:
        sys.exit("not enough memory available to start a probe safely")
    proc = subprocess.Popen([sys.executable, "-u", __file__, "--child", args[0], json.dumps([json.loads(a) for a in args[1:]]), str(out), uploads or "", settings],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    import threading

    peak, lowest, killed = [0], [total], []

    def watch():
        p = psutil.Process(proc.pid)
        while proc.poll() is None:
            peak[0] = max(peak[0], _footprint(p))
            free = psutil.virtual_memory().available
            lowest[0] = min(lowest[0], free)
            if free < floor * total:
                killed.append(free)
                proc.kill()
                return
            time.sleep(0.5)

    threading.Thread(target=watch, daemon=True).start()
    for line in proc.stdout:
        if "Redirects are currently not supported" in line:
            continue
        print(line, end="", flush=True)
        if line.startswith("JOB ") and " done " in line:
            print(f"PEAK so far {peak[0] / 2**30:.1f} GB footprint; lowest available {lowest[0] / 2**30:.0f} GB", flush=True)
            peak[0] = 0  # the next job's own peak (the loaded model still counts: it is in the footprint)
    proc.wait()
    if killed:
        print(f"KILLED by the watchdog: {killed[0] / 2**30:.0f} GB available; the probe's own footprint peaked at {peak[0] / 2**30:.1f} GB", flush=True)
    print(f"exit {proc.returncode}", flush=True)
    sys.exit(proc.returncode or bool(killed))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--child":
        child(sys.argv[2], json.loads(sys.argv[3]), sys.argv[4], sys.argv[5] or None, json.loads(sys.argv[6]))
    else:
        main()
