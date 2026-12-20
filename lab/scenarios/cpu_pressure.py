import argparse
import time

parser = argparse.ArgumentParser()
parser.add_argument("--duration", type=int, required=True)
args = parser.parse_args()

if not 1 <= args.duration <= 300:
    parser.error("Duration must be between 1 and 300 seconds")

print("CPU pressure started", flush=True)

deadline = time.monotonic() + args.duration

while time.monotonic() < deadline:
    pass

print("CPU pressure finished", flush=True)
