#!/usr/bin/env python3
"""Exercise web/firmware/jffs2put.c against generated JFFS2 images.

Needs a host C compiler. Run: python3 tests/test_jffs2put.py
"""
import os
import pathlib
import struct
import subprocess
import tempfile
import unittest
import zlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
BLOCK = 0x20000
PAGE = 2048


def crc(data):
    # JFFS2 uses a zero seed and no final inversion.
    return zlib.crc32(data, 0xFFFFFFFF) ^ 0xFFFFFFFF


def header(kind, total):
    head = struct.pack("<HHI", 0x1985, kind, total)
    return head + struct.pack("<I", crc(head))


def dirent(name, ino, version):
    body = header(0xE001, 40 + len(name)) + struct.pack("<IIIIBBH", 1, version, ino, 0, len(name), 8, 0)
    return align(body + struct.pack("<II", crc(body), crc(name)) + name)


def inode(ino, version, data, offset=0, size=None):
    body = header(0xE002, 68 + len(data)) + struct.pack(
        "<IIIHHIIIIIIIBBH", ino, version, 0o100644, 0, 0,
        offset + len(data) if size is None else size, 0, 0, 0, offset, len(data), len(data), 0, 0, 0)
    body += struct.pack("<I", crc(data))
    return align(body + struct.pack("<I", crc(body[:60])) + data)


def align(data):
    return data + b"\0" * (-len(data) % 4)


def read_root(image):
    """Return {name: contents} using JFFS2 newest-version-wins rules."""
    names, chunks = {}, {}
    for start in range(0, len(image), BLOCK):
        block, pos = image[start:start + BLOCK], 0
        while pos + 12 <= BLOCK:
            magic, kind, total, hcrc = struct.unpack_from("<HHII", block, pos)
            if magic != 0x1985 or crc(block[pos:pos + 8]) != hcrc or pos + total > BLOCK:
                pos += 4
                continue
            node = block[pos:pos + total]
            pos += (total + 3) & ~3
            if kind == 0xE001 and crc(node[:32]) == struct.unpack_from("<I", node, 32)[0]:
                _, version, ino, _, length = struct.unpack_from("<IIIIB", node, 12)
                name = node[40:40 + length]
                if crc(name) == struct.unpack_from("<I", node, 36)[0] and version > names.get(name, (0, 0))[0]:
                    names[name] = (version, ino)
            elif kind == 0xE002 and crc(node[:60]) == struct.unpack_from("<I", node, 64)[0]:
                ino, version = struct.unpack_from("<II", node, 12)
                size, = struct.unpack_from("<I", node, 28)
                offset, csize = struct.unpack_from("<II", node, 44)
                data = node[68:68 + csize]
                if crc(data) == struct.unpack_from("<I", node, 60)[0]:
                    chunks.setdefault(ino, []).append((version, size, offset, data))
    result = {}
    for name, (_, ino) in names.items():
        if ino:
            out = bytearray()
            for _, size, offset, data in sorted(chunks.get(ino, [])):
                out = bytearray(out[:size].ljust(size, b"\0"))
                out[offset:offset + len(data)] = data
            result[name.decode()] = bytes(out)
    return result


FACTORY = {"hwver": b"3\n", "bpcmap.bin": os.urandom(3000), "wpa_supplicant.conf": b"old\n"}


def volume(files=FACTORY, blocks=24, start=0):
    log = b"".join(inode(i + 2, 1, d) + dirent(n.encode(), i + 2, i + 1) for i, (n, d) in enumerate(files.items()))
    image = b"\xff" * (BLOCK * start) + log
    return image.ljust(BLOCK * blocks, b"\xff")


class Jffs2PutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.dir = pathlib.Path(cls.temp.name)
        cls.tool = cls.dir / "jffs2put"
        subprocess.run([os.environ.get("CC", "cc"), "-O1", "-Wall", "-Wextra", "-Werror",
                        "-fsanitize=address,undefined", "-DJFFS2PUT_HOSTED", "-DJFFS2PUT_IMAGE",
                        "-o", cls.tool, ROOT / "web/firmware/jffs2put.c"], check=True)
        cls.payload = {
            "nest_rtsp": os.urandom(133000), "nest_onvif": os.urandom(133000), "dropbear": os.urandom(68001),
            "wpa_supplicant.conf": b"new\n", "ie_auto.sh": b"#!/bin/sh\n",
        }
        (cls.dir / "payload").mkdir()
        for name, data in cls.payload.items():
            (cls.dir / "payload" / name).write_bytes(data)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def run_tool(self, command, image, hwver="3"):
        path = self.dir / "flash.img"
        path.write_bytes(image)
        args = [self.tool, command, path, hwver]
        if command == "install":
            args += [self.dir / "payload", *(f"{name}:755" for name in self.payload)]
        done = subprocess.run(args, capture_output=True, text=True)
        self.assertNotIn("Sanitizer", done.stderr)
        self.assertNotIn("runtime error", done.stderr)
        return done.returncode, path.read_bytes(), done.stdout

    def assertRefused(self, image, message, hwver="3"):
        for command in ("check", "install"):
            code, after, out = self.run_tool(command, image, hwver)
            self.assertEqual(code, 1, out)
            self.assertIn(message, out)
            self.assertEqual(after, image, "a refused run must not write")

    def test_reader_matches_fixture(self):
        self.assertEqual(read_root(volume()), FACTORY)

    def test_check_never_writes(self):
        code, after, out = self.run_tool("check", volume())
        self.assertEqual(code, 0, out)
        self.assertEqual(after, volume())

    def test_install_keeps_existing_blocks_and_files(self):
        for start in (0, 7, 23):
            before = volume(start=start)
            code, after, out = self.run_tool("install", before)
            self.assertEqual(code, 0, out)
            self.assertEqual(read_root(after), {**FACTORY, **self.payload})
            self.assertEqual(after[start * BLOCK:(start + 1) * BLOCK], before[start * BLOCK:(start + 1) * BLOCK])

    def test_reinstall(self):
        image = volume()
        for _ in range(3):
            code, image, out = self.run_tool("install", image)
            self.assertEqual(code, 0, out)
        self.assertEqual(read_root(image), {**FACTORY, **self.payload})

    def test_power_loss_after_any_page_is_all_or_nothing(self):
        before = volume()
        _, after, _ = self.run_tool("install", before)
        state = bytearray(before)
        complete = {**FACTORY, **self.payload}
        pages = [p for p in range(0, len(after), PAGE) if after[p:p + PAGE] != before[p:p + PAGE]]
        # Everything except the final page leaves the original files in charge.
        for p in pages[:-1]:
            state[p:p + PAGE] = after[p:p + PAGE]
        self.assertEqual(read_root(bytes(state)), FACTORY)
        state[pages[-1]:pages[-1] + PAGE] = after[pages[-1]:pages[-1] + PAGE]
        self.assertEqual(read_root(bytes(state)), complete)

    def test_refusals(self):
        self.assertRefused(volume({**FACTORY, "hwver": b"4\n"}), "hwver does not match")
        self.assertRefused(volume({**FACTORY, "hwver": b"33\n"}), "unreadable")
        self.assertRefused(volume({"bpcmap.bin": b"x"}), "no hwver file")
        self.assertRefused(b"\xff" * BLOCK * 24, "no JFFS2 data")
        self.assertRefused(b"UBI#" + b"\0" * (BLOCK * 24 - 4), "no JFFS2 data")

    def test_low_space_is_refused(self):
        full = bytearray(volume())
        for block in range(1, 19):
            full[block * BLOCK] = 0
        self.assertRefused(bytes(full), "not enough empty flash blocks")

    def test_newest_hwver_entry_wins(self):
        log = inode(2, 1, b"4\n") + dirent(b"hwver", 2, 1) + dirent(b"hwver", 3, 5) + inode(3, 1, b"3\n")
        code, _, out = self.run_tool("check", log.ljust(BLOCK * 24, b"\xff"))
        self.assertEqual(code, 0, out)
        self.assertRefused((log + dirent(b"hwver", 0, 6)).ljust(BLOCK * 24, b"\xff"), "no hwver file")


if __name__ == "__main__":
    unittest.main()
