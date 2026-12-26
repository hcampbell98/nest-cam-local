#!/usr/bin/env python3
"""Host-side unit tests for nest_rtsp/status_led.h."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

HARNESS_C = r'''
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "status_led.h"

int main(int argc, char **argv) {
    if (argc < 4) return 2;
    const char *root = argv[1];
    const char *hwver_path = argv[2];
    const char *mode_str = argv[3];

    status_led_state_t st;
    status_led_init_with_paths(&st, status_led_parse_mode(mode_str), root, hwver_path);

    for (int i = 4; i < argc; i++) {
        if (strcmp(argv[i], "play") == 0) {
            status_led_update(&st, true);
        } else if (strcmp(argv[i], "idle") == 0) {
            status_led_update(&st, false);
        } else if (strcmp(argv[i], "shutdown") == 0) {
            status_led_shutdown(&st);
        } else {
            return 3;
        }
    }
    return 0;
}
'''


class StatusLedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmpdir = tempfile.TemporaryDirectory()
        src = Path(cls._tmpdir.name) / "harness.c"
        cls.bin_path = Path(cls._tmpdir.name) / "harness"
        src.write_text(HARNESS_C, encoding="utf-8")
        subprocess.run(
            ["cc", "-std=gnu99", "-Wall", "-Wextra", "-Werror",
             f"-I{REPO_ROOT / 'nest_rtsp'}", str(src), "-o", str(cls.bin_path)],
            check=True,
        )

    @classmethod
    def tearDownClass(cls):
        cls._tmpdir.cleanup()

    def _make_mock_sysfs(self, root: Path, hwver: str):
        hwver_file = root / "hwver"
        hwver_file.write_text(f"{hwver}\n", encoding="utf-8")
        for ch in range(3):
            d = root / "sys" / "class" / "leds" / f"lp5521:channel{ch}"
            d.mkdir(parents=True)
            (d / "brightness").write_text("99", encoding="utf-8")
            (d / "led_current").write_text("99", encoding="utf-8")
        gpio_dir = root / "sys" / "class" / "gpio"
        gpio_dir.mkdir(parents=True)
        (gpio_dir / "export").write_text("", encoding="utf-8")
        for pin in (45, 46, 90):
            p = gpio_dir / f"gpio{pin}"
            p.mkdir()
            (p / "direction").write_text("in", encoding="utf-8")
            (p / "value").write_text("9", encoding="utf-8")
        return hwver_file

    def _run(self, root: Path, hwver_file: Path, mode: str, *events: str):
        subprocess.run(
            [str(self.bin_path), str(root), str(hwver_file), mode, *events],
            check=True,
        )

    def _read(self, path: Path) -> str:
        return path.read_text(encoding="utf-8").strip()

    def test_nest_cam_on_uses_lp5521_green_and_never_touches_ir_gpios(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hw = self._make_mock_sysfs(root, "5")
            self._run(root, hw, "on")
            # Green (channel1) lit; red/blue off
            self.assertEqual(self._read(root / "sys/class/leds/lp5521:channel0/brightness"), "0")
            self.assertEqual(self._read(root / "sys/class/leds/lp5521:channel1/brightness"), "128")
            self.assertEqual(self._read(root / "sys/class/leds/lp5521:channel1/led_current"), "50")
            self.assertEqual(self._read(root / "sys/class/leds/lp5521:channel2/brightness"), "0")
            # GPIO 45/46 (IR filter on hwver 4/5) completely untouched
            for pin in (45, 46, 90):
                self.assertEqual(self._read(root / f"sys/class/gpio/gpio{pin}/direction"), "in")
                self.assertEqual(self._read(root / f"sys/class/gpio/gpio{pin}/value"), "9")

    def test_nest_cam_viewing_toggles_with_rtsp_clients(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hw = self._make_mock_sysfs(root, "4")
            self._run(root, hw, "viewing")
            self.assertEqual(self._read(root / "sys/class/leds/lp5521:channel1/brightness"), "0")

            self._run(root, hw, "viewing", "play")
            self.assertEqual(self._read(root / "sys/class/leds/lp5521:channel1/brightness"), "128")
            self.assertEqual(self._read(root / "sys/class/leds/lp5521:channel1/led_current"), "50")

            self._run(root, hw, "viewing", "play", "idle")
            self.assertEqual(self._read(root / "sys/class/leds/lp5521:channel1/brightness"), "0")

    def test_nest_cam_off_zeros_brightness_and_current(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hw = self._make_mock_sysfs(root, "5")
            self._run(root, hw, "off", "play")
            for ch in range(3):
                self.assertEqual(self._read(root / f"sys/class/leds/lp5521:channel{ch}/brightness"), "0")
                self.assertEqual(self._read(root / f"sys/class/leds/lp5521:channel{ch}/led_current"), "0")

    def test_dropcam_pro_drives_blue_gpio_and_not_lp5521(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hw = self._make_mock_sysfs(root, "3")
            self._run(root, hw, "on")
            self.assertEqual(self._read(root / "sys/class/gpio/gpio46/direction"), "out")
            self.assertEqual(self._read(root / "sys/class/gpio/gpio46/value"), "1")
            self.assertEqual(self._read(root / "sys/class/gpio/gpio45/value"), "0")
            self.assertEqual(self._read(root / "sys/class/gpio/gpio90/value"), "0")
            # LP5521 untouched on hwver 3
            self.assertEqual(self._read(root / "sys/class/leds/lp5521:channel1/brightness"), "99")

            # Viewing mode turns blue on when playing and off when idle
            self._run(root, hw, "viewing")
            self.assertEqual(self._read(root / "sys/class/gpio/gpio46/value"), "0")
            self._run(root, hw, "viewing", "play")
            self.assertEqual(self._read(root / "sys/class/gpio/gpio46/value"), "1")
            self._run(root, hw, "viewing", "play", "idle")
            self.assertEqual(self._read(root / "sys/class/gpio/gpio46/value"), "0")

            # Shutdown turns LED off
            self._run(root, hw, "on", "shutdown")
            self.assertEqual(self._read(root / "sys/class/gpio/gpio46/value"), "0")


if __name__ == "__main__":
    unittest.main()
