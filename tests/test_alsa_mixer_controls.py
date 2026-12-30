#!/usr/bin/env python3
"""Exercise the RTSP restart loop with a mock mixer and no camera services."""
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
MIC = ["ALC Enable=on", "Capture Boost(+20dB)=on", "Capture PGA=32"]
SPEAKER = ["PCM=255", "Speaker=57"]

# Only shell builtins and a private copy of the config are needed. Record even
# failed attempts so a skipped retry cannot masquerade as a quiet retry.
MOCKS = r"""
amixer() {
  [ "$#" = 4 ] && [ "$1 $2" = "-q sset" ] || exit 2
  printf '%s=%s\n' "$3" "$4" >> calls
  case "$missing" in
    *"|$3|"*) echo "amixer: Unable to find simple control '$3',0" >&2; return 1 ;;
  esac
  return 0
}
nest_rtsp() {
  echo "$*" >> launches
}
cat() {
  read -r mode < "$1" && echo "$mode"
}
attempt=1
sleep() {
  attempt=$((attempt + 1))
  [ -f "$attempt.conf" ] || exit 0
}
"""


def run_case(script, mode, configs=("",)):
    # Exclude boot, GPIO, ONVIF and encoder initialization entirely. Vitest
    # compares the generated WebUSB restart loop with the one exercised here.
    loop = script.rindex("while true; do\n")
    start = script.rindex("\nfi\n", 0, loop) + len("\nfi\n")
    body = script.index("  set --\n", loop)
    code = script[start:loop + len("while true; do\n")] + script[body:]
    code = code.replace("/mnt/dropcam/nest_rtsp ", "nest_rtsp ")
    code = code.replace("/mnt/dropcam/", "./")
    assert not any(path in code for path in ("/mnt/", "/sys/", "/proc/", "/usr/", "/tmp/"))

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "camera.conf").write_text('. "./$attempt.conf"\n')
        if mode is not None:
            (root / "audio.mode").write_text(mode + "\n")
        for i, conf in enumerate(configs, 1):
            (root / f"{i}.conf").write_text(conf)
        proc = subprocess.run(
            ["/bin/sh"], input=MOCKS + code, cwd=root, env={"PATH": tmp},
            capture_output=True, text=True, check=True, timeout=10,
        )
        assert not proc.stdout, proc.stdout
        launches = (root / "launches").read_text().splitlines()
        assert len(launches) == len(configs), launches
        for args in launches:
            assert ("--mic" in args.split()) == (mode in ("mic", "two-way")), args
            assert ("--speaker" in args.split()) == (mode in ("speaker", "two-way")), args
        calls = root / "calls"
        attempts = calls.read_text().splitlines() if calls.exists() else []
        return attempts, proc.stderr.splitlines()


def main():
    script = (ROOT / "local_start.sh").read_text()
    subprocess.run(["/bin/sh", "-n"], input=script, text=True, check=True, timeout=10)
    modes = {None: [], "off": [], "mic": MIC, "speaker": SPEAKER, "two-way": MIC + SPEAKER}
    for mode, expected in modes.items():
        result = run_case(script, mode)
        assert result == (expected, []), (mode, result)

    overrides = 'MIC_ALC=off\nMIC_BOOST=""\nMIC_GAIN=24\nSPEAKER_PCM=""\nSPEAKER_VOL=50\n'
    tuned = ["ALC Enable=off", "Capture PGA=24", "Speaker=50"]
    assert run_case(script, "two-way", [overrides]) == (tuned, [])

    # ALC recovers while Speaker keeps failing. Both are retried, and
    # camera.conf changes take effect even during consecutive failures.
    both = 'missing="|ALC Enable|Speaker|"\n'
    speaker = 'missing="|Speaker|"\n'
    calls, errors = run_case(script, "two-way", [both, both + overrides, speaker, both])
    assert calls == MIC + SPEAKER + tuned + (MIC + SPEAKER) * 2
    alc_error = "amixer: Unable to find simple control 'ALC Enable',0"
    speaker_error = "amixer: Unable to find simple control 'Speaker',0"
    assert errors == [alc_error, speaker_error, alc_error], errors

    # Even alternating failures are bounded, without stopping retries.
    calls, errors = run_case(script, "speaker", [speaker, 'missing=""'] * 15)
    assert calls == SPEAKER * 30
    assert errors[:-1] == [speaker_error] * 10 and "Suppressing" in errors[-1], errors
    print("PASS WM8974 modes, overrides, retries, recovery and bounded diagnostics")


if __name__ == "__main__":
    main()
