#ifndef NEST_STATUS_LED_H
#define NEST_STATUS_LED_H

#include <fcntl.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#ifndef STATUS_LED_SYSFS_ROOT
#define STATUS_LED_SYSFS_ROOT ""
#endif

#ifndef STATUS_LED_HWVER_PATH
#define STATUS_LED_HWVER_PATH "/mnt/dropcam/hwver"
#endif

/* Dropcam Pro (hwver=3) status LED GPIOs (active-high).
 * Never drive GPIO 45/46 on hwver 4/5 where they control the IR cut filter. */
#define PRO_LED_YELLOW_GPIO 45
#define PRO_LED_BLUE_GPIO   46
#define PRO_LED_RED_GPIO    90

/* LP5521 (hwver 4/5) RGB LED channels: 0=red, 1=green, 2=blue. */
#define LP5521_GREEN_CHANNEL 1
#define LP5521_LED_CURRENT   "50"   /* 5.0 mA (0.1 mA units) */
#define LP5521_BRIGHTNESS_ON "128"  /* 50% PWM duty */

typedef enum {
    STATUS_LED_ON = 0,
    STATUS_LED_VIEWING = 1,
    STATUS_LED_OFF = 2,
} status_led_mode_t;

typedef struct {
    status_led_mode_t mode;
    int hwver;
    int lit; /* -1 = uninitialized, 0 = off, 1 = on */
    const char *sysfs_root;
} status_led_state_t;

static inline status_led_mode_t status_led_parse_mode(const char *s) {
    if (!s || !s[0]) return STATUS_LED_ON;
    if (strcmp(s, "off") == 0 || strcmp(s, "0") == 0 || strcmp(s, "false") == 0)
        return STATUS_LED_OFF;
    if (strcmp(s, "viewing") == 0 || strcmp(s, "view") == 0 || strcmp(s, "active") == 0)
        return STATUS_LED_VIEWING;
    return STATUS_LED_ON;
}

static inline const char *status_led_mode_name(status_led_mode_t mode) {
    switch (mode) {
    case STATUS_LED_OFF:     return "off";
    case STATUS_LED_VIEWING: return "viewing";
    default:                 return "on";
    }
}

static inline int status_led_write_file(const char *path, const char *val) {
    int fd = open(path, O_WRONLY | O_TRUNC);
    if (fd < 0) return -1;
    size_t len = strlen(val);
    ssize_t n = write(fd, val, len);
    close(fd);
    return (n == (ssize_t)len) ? 0 : -1;
}

static inline int status_led_read_hwver(const char *path) {
    FILE *f = fopen(path, "r");
    if (!f) return -1;
    int v = -1;
    if (fscanf(f, "%d", &v) != 1) v = -1;
    fclose(f);
    return v;
}

static inline void status_led_pro_gpio_init(const char *root, int pin) {
    char path[160];
    snprintf(path, sizeof(path), "%s/sys/class/gpio/gpio%d", root, pin);
    if (access(path, F_OK) != 0) {
        char exp_path[160], num[16];
        snprintf(exp_path, sizeof(exp_path), "%s/sys/class/gpio/export", root);
        snprintf(num, sizeof(num), "%d", pin);
        status_led_write_file(exp_path, num);
    }
    snprintf(path, sizeof(path), "%s/sys/class/gpio/gpio%d/direction", root, pin);
    status_led_write_file(path, "out");
}

static inline void status_led_pro_gpio_set(const char *root, int pin, int val) {
    char path[160];
    snprintf(path, sizeof(path), "%s/sys/class/gpio/gpio%d/value", root, pin);
    status_led_write_file(path, val ? "1" : "0");
}

static inline void status_led_lp5521_set(const char *root, bool lit, bool zero_current) {
    char path[160];
    for (int ch = 0; ch < 3; ch++) {
        if (lit && ch == LP5521_GREEN_CHANNEL) {
            snprintf(path, sizeof(path), "%s/sys/class/leds/lp5521:channel%d/led_current", root, ch);
            status_led_write_file(path, LP5521_LED_CURRENT);
            snprintf(path, sizeof(path), "%s/sys/class/leds/lp5521:channel%d/brightness", root, ch);
            status_led_write_file(path, LP5521_BRIGHTNESS_ON);
        } else {
            snprintf(path, sizeof(path), "%s/sys/class/leds/lp5521:channel%d/brightness", root, ch);
            status_led_write_file(path, "0");
            if (zero_current) {
                snprintf(path, sizeof(path), "%s/sys/class/leds/lp5521:channel%d/led_current", root, ch);
                status_led_write_file(path, "0");
            }
        }
    }
}

static inline void status_led_apply(status_led_state_t *st, bool lit, bool force_zero_current) {
    int want = lit ? 1 : 0;
    if (st->lit == want && !force_zero_current) return;
    st->lit = want;
    const char *root = st->sysfs_root ? st->sysfs_root : "";
    if (st->hwver == 3) {
        status_led_pro_gpio_set(root, PRO_LED_YELLOW_GPIO, 0);
        status_led_pro_gpio_set(root, PRO_LED_RED_GPIO, 0);
        status_led_pro_gpio_set(root, PRO_LED_BLUE_GPIO, want);
    } else {
        bool zero_cur = force_zero_current || (st->mode == STATUS_LED_OFF && !lit);
        status_led_lp5521_set(root, lit, zero_cur);
    }
}

static inline void status_led_init_with_paths(status_led_state_t *st,
                                              status_led_mode_t mode,
                                              const char *sysfs_root,
                                              const char *hwver_path) {
    st->mode = mode;
    st->hwver = status_led_read_hwver(hwver_path);
    st->lit = -1;
    st->sysfs_root = sysfs_root ? sysfs_root : "";
    if (st->hwver == 3) {
        status_led_pro_gpio_init(st->sysfs_root, PRO_LED_YELLOW_GPIO);
        status_led_pro_gpio_init(st->sysfs_root, PRO_LED_BLUE_GPIO);
        status_led_pro_gpio_init(st->sysfs_root, PRO_LED_RED_GPIO);
    }
    status_led_apply(st, mode == STATUS_LED_ON, mode == STATUS_LED_OFF);
}

static inline void status_led_init(status_led_state_t *st, status_led_mode_t mode) {
    status_led_init_with_paths(st, mode, STATUS_LED_SYSFS_ROOT, STATUS_LED_HWVER_PATH);
}

static inline void status_led_update(status_led_state_t *st, bool any_playing) {
    bool want = false;
    if (st->mode == STATUS_LED_ON) want = true;
    else if (st->mode == STATUS_LED_VIEWING) want = any_playing;
    status_led_apply(st, want, false);
}

static inline void status_led_shutdown(status_led_state_t *st) {
    status_led_apply(st, false, true);
}

#endif /* NEST_STATUS_LED_H */
