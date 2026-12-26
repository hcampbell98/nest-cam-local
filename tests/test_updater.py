#!/usr/bin/env python3
"""Check the version rules in the camera's local update page."""
import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'nest_onvif' / 'nest_onvif.c'
# Run the production version guard with its files redirected to a directory.
HARNESS = r'''
#include <stdio.h>
#include <string.h>
static const char *dir;
static FILE *fake_fopen(const char *path, const char *mode) {
    char p[512];
    snprintf(p, sizeof(p), "%s%s", dir, strrchr(path, '/'));
    return fopen(p, mode);
}
#define fopen fake_fopen
#define main camera_main
#include SOURCE
#undef main
int main(int argc, char **argv) {
    if (argc < 2) return 2;
    dir = argv[1];
    puts(bundle_supports_camera() ? "yes" : "no");
    return 0;
}
'''


def page_script():
    """Return the update page's JavaScript as the browser receives it."""
    body = SOURCE.read_text().split('static void handle_update_page', 1)[1].split('send_http_response', 1)[0]
    body = re.sub(r'/\*.*?\*/', '', body)
    html = ''.join(json.loads(s) for s in re.findall(r'"(?:[^"\\]|\\.)*"', body))
    return html.split('<script>', 1)[1].split('</script>', 1)[0]


class Updater(unittest.TestCase):
    def test_page_script_parses(self):
        subprocess.run(['node', '--check', '-'], input=page_script(), text=True, check=True)

    def test_version_order(self):
        script = page_script()
        funcs = script[script.index('const ver='):script.index('c.onclick=')]
        cases = [
            ('v1.2.3-local', '1.3.0-local-rc1', -1),
            ('v1.3.0-local', '1.3.0-local-rc1', 1),
            ('v1.3.0-local-rc2', '1.3.0-local-rc1', 1),
            ('v1.3.0-local-rc10', '1.3.0-local-rc2', 1),
            ('v1.2.3-local', '1.2.3-local', 0),
            ('v1.10.0-local', '1.9.0-local', 1),
            ('nightly', '1.2.3-local', None),
        ]
        js = funcs + f'console.log(JSON.stringify({json.dumps(cases)}.map(c=>cmp(c[0],c[1]))))'
        out = subprocess.run(['node', '-e', js], check=True, capture_output=True, text=True).stdout
        self.assertEqual(json.loads(out), [c[2] for c in cases])

    def test_pro_rejects_bundles_without_support(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / 'h.c').write_text(HARNESS)
            subprocess.run(['cc', '-std=gnu99', '-w', f'-DSOURCE="{SOURCE}"', f'-I{SOURCE.parent}',
                            tmp / 'h.c', SOURCE.parent / 'nest_events.c', '-lcrypt', '-o', tmp / 'h'], check=True)
            for hwver, version, want in [
                ('3', '1.2.3-local', 'no'), ('3', None, 'no'), ('3', 'nightly', 'no'),
                ('3', '1.3.0-local-rc1', 'yes'), ('3', '1.10.0-local', 'yes'), ('3', '2.0.0-local', 'yes'),
                ('4', '1.2.3-local', 'yes'), ('5', None, 'yes'), (None, '1.2.3-local', 'yes'),
            ]:
                with self.subTest(hwver=hwver, version=version):
                    for name, text in (('hwver', hwver), ('VERSION', version)):
                        (tmp / name).unlink(missing_ok=True)
                        if text:
                            (tmp / name).write_text(text + '\n')
                    out = subprocess.run([tmp / 'h', tmp], check=True, capture_output=True, text=True).stdout
                    self.assertEqual(out.strip(), want)


if __name__ == '__main__':
    unittest.main()
