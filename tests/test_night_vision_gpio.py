#!/usr/bin/env python3
"""Check which GPIOs nest_rtsp drives for each camera's infrared filter."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
# Record sysfs writes from the production code instead of touching the host.
HARNESS = r'''
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
static char last[256];
static int fake_open(const char *path, int flags, ...) {
    (void)flags;
    snprintf(last, sizeof(last), "%s", path);
    return open("/dev/null", O_WRONLY);
}
static ssize_t fake_write(int fd, const void *buf, size_t n) {
    (void)fd;
    if (strncmp(last, "/sys/", 5) == 0) printf("%s=%.*s\n", last + 5, (int)n, (const char *)buf);
    return (ssize_t)n;
}
#define open fake_open
#define write fake_write
#define main camera_main
#include SOURCE
#undef main
int main(int argc, char **argv) {
    nv_state_t nv;
    if (argc < 3) return 2;
    if (strcmp(argv[1], "3") == 0) g_nv_board = &NV_BOARD_PRO;
    nv_init(&nv, NV_MODE_AUTO, strcmp(argv[2], "locked") == 0);
    for (int night = 1; night >= 0; night--) {
        printf("-- %s\n", night ? "night" : "day");
        nv_pulse_ir_filter(&nv, night);
        nv_set_ir_pwm(&nv, night ? 250 : 0);
        nv.coil_off_ms = mono_ms();
        nv_poll_coil(&nv);
    }
    printf("-- shutdown\n");
    nv_shutdown(&nv);
    printf("-- mode %d\n", nv.mode);
    return 0;
}
'''
PWM = "class/backlight/pwm-backlight.0/brightness"


def pin(number, attr, value):
    return f"class/gpio/gpio{number}/{attr}={value}"


class NightVisionGpioTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.exe = Path(cls.temp.name) / "nv"
        source = Path(cls.temp.name) / "nv.c"
        source.write_text(HARNESS)
        subprocess.run([os.environ.get("CC", "cc"), "-std=gnu99", "-w", "-ffunction-sections", "-Wl,--gc-sections",
                        "-Wl,--unresolved-symbols=ignore-all", f'-DSOURCE="{ROOT}/nest_rtsp/nest_rtsp.c"',
                        "-I", ROOT / "nest_rtsp", source, "-o", cls.exe], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def writes(self, hwver, locked="unlocked"):
        return subprocess.run([self.exe, hwver, locked], check=True, capture_output=True, text=True).stdout.splitlines()

    def test_nest_cameras_keep_active_low_filter_on_45_and_46(self):
        self.assertEqual(self.writes("5"), [
            "class/gpio/export=45", "class/gpio/export=46",
            pin(45, "direction", "high"), pin(46, "direction", "low"), f"{PWM}=0",
            "-- night", pin(46, "value", 1), pin(45, "value", 0), f"{PWM}=250", pin(45, "value", 1),
            "-- day", pin(46, "value", 0), pin(45, "value", 0), f"{PWM}=0", pin(45, "value", 1),
            "-- shutdown", pin(45, "value", 1), "-- mode 0",
        ])

    def test_pro_drives_nothing_by_default(self):
        self.assertEqual(self.writes("3", "locked"), ["-- night", "-- day", "-- shutdown", "-- mode 1"])

    def test_pro_opt_in_uses_its_own_pins_and_returns_the_coil_to_idle(self):
        self.assertEqual(self.writes("3"), [
            "class/gpio/export=88", "class/gpio/export=89", "class/gpio/export=16",
            pin(88, "direction", "low"), pin(89, "direction", "low"), pin(16, "direction", "low"),
            pin(16, "value", 0), f"{PWM}=0",
            "-- night", pin(89, "value", 1), pin(88, "value", 1), pin(16, "value", 1), f"{PWM}=250", pin(88, "value", 0),
            "-- day", pin(89, "value", 0), pin(88, "value", 1), pin(16, "value", 0), f"{PWM}=0", pin(88, "value", 0),
            "-- shutdown", pin(88, "value", 0), "-- mode 0",
        ])


if __name__ == "__main__":
    unittest.main()
