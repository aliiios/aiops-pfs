"""Bounded RAM pressure for lab-api in its private cgroup v2 namespace."""

import argparse
import mmap
import signal
import time
from contextlib import ExitStack
from pathlib import Path

MIB = 1024 * 1024
MAX_ALLOCATION = 180
MAX_CUTOFF = 230
LAB_LIMIT = 256 * MIB
CHUNK = 4 * MIB
POLL = 0.2
CGROUP = Path("/sys/fs/cgroup")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--duration", type=int, required=True,
                        help="Seconds to hold after ramp-up (1-300)")
    parser.add_argument("--allocation-mib", type=int, default=MAX_ALLOCATION,
                        help="Additional RAM in MiB (1-180, default 180)")
    parser.add_argument("--cutoff-mib", type=int, default=MAX_CUTOFF,
                        help="Total cgroup cutoff in MiB (default and maximum 230)")
    args = parser.parse_args(argv)
    if not 1 <= args.duration <= 300:
        parser.error("Duration must be between 1 and 300 seconds")
    if not 1 <= args.allocation_mib <= MAX_ALLOCATION:
        parser.error("Allocation must be between 1 and 180 MiB")
    if not args.allocation_mib < args.cutoff_mib <= MAX_CUTOFF:
        parser.error("Cutoff must exceed allocation and be at most 230 MiB")
    return args


def log(message):
    print(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), message, flush=True)


def counter(value):
    number = int(value)
    if number < 0:
        raise ValueError("Negative cgroup counter")
    return number


def events(name, required):
    values = {}
    for line in (CGROUP / name).read_text().splitlines():
        key, value = line.split()
        values[key] = counter(value)
    if not required <= values.keys():
        raise ValueError(f"Incomplete {name}")
    return values


def check(cutoff, baseline=None, upcoming=0):
    limit = (CGROUP / "memory.max").read_text().strip()
    if limit != str(LAB_LIMIT):
        raise RuntimeError(f"Expected lab-api memory.max={LAB_LIMIT}, got {limit}")
    memory = events("memory.events", {"max", "oom", "oom_kill"})
    swap = events("memory.swap.events", {"high", "max", "fail"})
    counters = {f"memory.{k}": v for k, v in memory.items()
                if k in ("high", "max") or k.startswith("oom")}
    counters.update({f"swap.{k}": v for k, v in swap.items()})
    if baseline is not None and counters != baseline:
        raise RuntimeError(f"Memory or swap events changed: {baseline} -> {counters}")
    swapped = counter((CGROUP / "memory.swap.current").read_text())
    if swapped:
        raise RuntimeError(f"Swap in use: {swapped} bytes")
    current = counter((CGROUP / "memory.current").read_text())
    if current + upcoming >= cutoff:
        raise RuntimeError(f"Cutoff {cutoff / MIB:g} MiB reached or projected: "
                           f"current={current / MIB:.2f} MiB, next={upcoming / MIB:g} MiB")
    return current, counters


def run(args, stopped):
    target = args.allocation_mib * MIB
    cutoff = args.cutoff_mib * MIB
    current, baseline = check(cutoff, upcoming=target)
    log(f"RAM pressure started: current={current / MIB:.2f} MiB, "
        f"target=+{args.allocation_mib} MiB, cutoff={args.cutoff_mib} MiB, "
        f"limit={LAB_LIMIT // MIB} MiB, swap=0, events={baseline}")

    allocated = 0
    with ExitStack() as mappings:
        while allocated < target:
            size = min(CHUNK, target - allocated)
            check(cutoff, baseline, size)
            if stopped():
                return
            block = mappings.enter_context(mmap.mmap(
                -1, size, flags=mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS))
            # Anonymous mappings are lazy. Write to each page to fault it in.
            for offset in range(0, size, mmap.PAGESIZE):
                block[offset] = 1
            allocated += size
            current, _ = check(cutoff, baseline)
            log(f"Ramp: allocated={allocated // MIB} MiB, current={current / MIB:.2f} MiB")
            if allocated < target:
                time.sleep(POLL)

        log(f"Holding allocation for {args.duration} seconds")
        deadline = time.monotonic() + args.duration
        next_log = time.monotonic() + 5
        while not stopped():
            current, _ = check(cutoff, baseline)
            now = time.monotonic()
            if now >= deadline:
                log("RAM holding finished")
                return
            if now >= next_log:
                log(f"Hold: current={current / MIB:.2f} MiB, swap=0")
                next_log = now + 5
            time.sleep(min(POLL, deadline - now))


def main():
    args = parse_args()
    received = None

    def interrupt(signum, frame):
        nonlocal received
        received = signum

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, interrupt)
    try:
        if Path("/proc/self/cgroup").read_text().strip() != "0::/":
            raise RuntimeError("Expected a private cgroup v2 root inside lab-api")
        run(args, lambda: received is not None)
    except (OSError, ValueError, RuntimeError, MemoryError) as exc:
        log(f"RAM pressure aborted: {type(exc).__name__}: {exc}")
        return 1
    finally:
        log("RAM pressure cleanup complete")
    if received is not None:
        log(f"RAM pressure interrupted by {signal.Signals(received).name}")
        return 128 + received
    log("RAM pressure finished")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
