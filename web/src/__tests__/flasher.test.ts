import { describe, expect, it } from 'vitest';
import { execFileSync } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { gunzipSync } from 'node:zlib';

import {
  extractBootstrapFromHd2,
  HAL_PATCH_V312,
  HD2_FIRMWARE_SIZE,
  sha256Hex,
  V312_BLD_SHA256,
  V312_HAL_SHA256,
} from '../fw/bootstrap';
import { generateShadowFile, sha512Crypt } from '../crypto/shadow';
import { buildCpioNewc, buildMergedInitrd, gzipCompress, mergeCpioNewc } from '../initrd/cpio';
import {
  A5S_ATAGS_ADDR,
  A5S_BLD_ADDR,
  A5S_BLD_JUMP_PATCH_ADDR,
  A5S_BLD_JUMP_PATCH_INSN,
  A5S_HAL_ADDR,
  A5S_INITRD_ADDR,
  A5S_KERNEL_ADDR,
  A5S_TRAMPOLINE_ADDR,
  AmbarellaLoader,
  HERO2_ALT_DDR_INIT_SEQ,
} from '../usb/ambarella';
import { JFFS2PUT_BIN, JFFS2PUT_SHA256 } from '../flasher/jffs2put';
import { MockUsbTransport } from '../usb/transport';
import {
  buildAutoreflashScript,
  buildCameraConf,
  buildLocalStartSh,
  buildOnvifConf,
  buildOverlayEntries,
  buildWpaSupplicantConf,
  type CameraConfig,
  type MirrorMode,
} from '../flasher/payload';

describe('bootstrap extraction (prepare-bootstrap port)', () => {
  it('has all 141 v312 HAL patch entries', () => {
    expect(HAL_PATCH_V312.length).toBe(141);
  });

  it('rejects wrong file sizes', async () => {
    await expect(extractBootstrapFromHd2(new Uint8Array(128))).rejects.toThrow(
      /Invalid HD2-firmware\.bin size/,
    );
  });

  it('rejects wrong SHA-256 even with exact file size', async () => {
    const fake = new Uint8Array(HD2_FIRMWARE_SIZE);
    await expect(extractBootstrapFromHd2(fake)).rejects.toThrow(/Unexpected HD2-firmware\.bin SHA-256/);
  });

  it('matches C prepare-bootstrap outputs byte-for-byte when HD2-firmware.bin is present locally', async () => {
    const localFw = resolve(process.cwd(), '../Dropcam-Rooter/gopro-usb-tools/HD2-firmware.bin');
    if (!existsSync(localFw)) return;
    const bytes = new Uint8Array(readFileSync(localFw));
    const res = await extractBootstrapFromHd2(bytes);
    expect(res.bldSha256).toBe(V312_BLD_SHA256);
    expect(res.halSha256).toBe(V312_HAL_SHA256);
  });
});

describe('glibc SHA-512-crypt ($6$) password hashing', () => {
  it('matches Ulrich Drepper / glibc official test vector', async () => {
    /* Official test vector from Ulrich Drepper SHA-crypt specification */
    const hash = await sha512Crypt('Hello world!', 'saltstring', 5000);
    expect(hash).toBe(
      '$6$saltstring$svn8UoSVapNtMuq1ukKS4tPQd8iKwSMHWjl/O817G3uBnIFNjnQJuesI68u4OTLiBFdcbYEdFCoEOfaS35inz1',
    );
  });

  it('generates a valid shadow file with no blank root password', async () => {
    const shadow = await generateShadowFile('SuperSecret123!');
    const lines = shadow.trim().split('\n');
    expect(lines[0]).toMatch(/^root:\$6\$[./0-9A-Za-z]{16}\$[./0-9A-Za-z]{86}:/);
    expect(lines[0]).not.toMatch(/^root::/);
    expect(lines.some((l) => l.startsWith('default:*:'))).toBe(true);
  });
});

describe('POSIX newc cpio and concatenated initramfs', () => {
  it('writes valid 070701 records, 4-byte aligned, with TRAILER!!!', () => {
    const enc = new TextEncoder();
    const archive = buildCpioNewc([
      { path: 'payload', mode: 0o040755 },
      { path: 'payload/hello.txt', mode: 0o100644, data: enc.encode('hello') },
    ]);
    const text = new TextDecoder('latin1').decode(archive);
    expect(text.startsWith('070701')).toBe(true);
    expect(text).toContain('payload/hello.txt');
    expect(text).toContain('TRAILER!!!');
    expect(archive.byteLength % 4).toBe(0);
  });

  it('merges overlay into a single gzipped cpio without duplicate paths', async () => {
    const enc = new TextEncoder();
    const baseCpio = buildCpioNewc([
      { path: 'init', mode: 0o100755, data: enc.encode('#!/bin/sh\n') },
      { path: 'usr/bin/autoreflash.sh', mode: 0o100755, data: enc.encode('OLD_SCRIPT') },
    ]);
    const baseGz = await gzipCompress(baseCpio);
    const { initrd } = await buildMergedInitrd(baseGz, [
      { path: 'usr/bin/autoreflash.sh', mode: 0o100755, data: enc.encode('NEW_SCRIPT') },
      { path: 'payload/test.txt', mode: 0o100644, data: enc.encode('ok') },
    ]);
    expect(initrd[0]).toBe(0x1f);
    expect(initrd[1]).toBe(0x8b);
    expect(initrd.byteLength % 4).toBe(0);
    const inflated = gunzipSync(initrd).toString('latin1');
    expect(inflated).toContain('NEW_SCRIPT');
    expect(inflated).not.toContain('OLD_SCRIPT');
    expect(inflated).toContain('payload/test.txt');
    expect(inflated.match(/usr\/bin\/autoreflash\.sh/g)?.length).toBe(1);
    expect(inflated.match(/TRAILER!!!/g)?.length).toBe(1);
  });

  it('merges cleanly with the real staged initrd_base.bin without duplicate autoreflash.sh or reordered parent dirs', async () => {
    const stagedInitrd = resolve(process.cwd(), 'public/assets/initrd_base.bin');
    if (!existsSync(stagedInitrd)) return;
    const baseGz = new Uint8Array(readFileSync(stagedInitrd));
    const enc = new TextEncoder();
    const { initrd } = await buildMergedInitrd(baseGz, [
      { path: 'usr', mode: 0o040755 },
      { path: 'usr/bin', mode: 0o040755 },
      { path: 'usr/bin/autoreflash.sh', mode: 0o100755, data: enc.encode('#!/bin/sh\necho NEST_LOCAL_TEST\n') },
      { path: 'payload', mode: 0o040755 },
      { path: 'payload/SHA256SUMS', mode: 0o100644, data: enc.encode('ok\n') },
    ]);
    const inflated = new Uint8Array(gunzipSync(initrd));
    const dec = new TextDecoder('latin1');
    const paths: string[] = [];
    let pos = 0;
    while (pos + 110 <= inflated.byteLength) {
      expect(dec.decode(inflated.subarray(pos, pos + 6))).toBe('070701');
      const fs = parseInt(dec.decode(inflated.subarray(pos + 54, pos + 62)), 16);
      const ns = parseInt(dec.decode(inflated.subarray(pos + 94, pos + 102)), 16);
      const name = dec.decode(inflated.subarray(pos + 110, pos + 110 + ns - 1));
      const dataStart = (pos + 110 + ns + 3) & ~3;
      pos = (dataStart + fs + 3) & ~3;
      if (name === 'TRAILER!!!') break;
      paths.push(name);
    }
    expect(paths.filter((p) => p === 'usr/bin/autoreflash.sh')).toEqual(['usr/bin/autoreflash.sh']);
    expect(paths.filter((p) => p === 'usr')).toEqual(['usr']);
    expect(paths.filter((p) => p === 'usr/bin')).toEqual(['usr/bin']);
    expect(paths.indexOf('usr')).toBeLessThan(paths.indexOf('usr/sbin/telnetd'));
    expect(paths.indexOf('usr/bin')).toBeLessThan(paths.indexOf('usr/bin/sha256sum'));
    expect(paths.indexOf('payload')).toBeLessThan(paths.indexOf('payload/SHA256SUMS'));
    expect(paths).not.toContain('initrd');
    expect(dec.decode(inflated)).toContain('NEST_LOCAL_TEST');
    expect(() => mergeCpioNewc(inflated, [])).not.toThrow();
  });
});

describe('payload and UBIFS autoreflash script generation', () => {
  const sampleCfg: CameraConfig = {
    wifiSsid: 'My "Test" WiFi',
    wifiPassword: 'password1234',
    onvifUser: 'admin',
    onvifPassword: 'stream-password',
    rootPassword: 'root-ssh-password',
    mirrorMode: 0,
    audioMode: 'mic',
    maxBitrateKbps: 2000,
    minBitrateKbps: 600,
    allowUnknownHwver: false,
    dryRun: false,
  };

  it('escapes quotes in wpa_supplicant.conf and validates onvif.conf', () => {
    const wpa = buildWpaSupplicantConf(sampleCfg.wifiSsid, sampleCfg.wifiPassword);
    expect(wpa).toContain('ssid="My \\"Test\\" WiFi"');
    expect(wpa).toContain('psk="password1234"');
    expect(buildOnvifConf('admin', 'secret')).toBe('admin:secret\n');
    expect(() => buildOnvifConf('admin', 'bad:pass')).toThrow();
  });

  it('writes mirror, bitrate, and status LED settings to camera.conf and sources it in local_start.sh', () => {
    const conf = buildCameraConf(sampleCfg);
    expect(conf).toContain('MIRROR_MODE=0');
    expect(conf).toContain('MAX_BITRATE=2000000');
    expect(conf).toContain('MIN_BITRATE=600000');
    expect(conf).toContain('STATUS_LED=on');
    expect(buildCameraConf({ ...sampleCfg, statusLed: 'viewing' })).toContain('STATUS_LED=viewing');
    expect(buildCameraConf({ ...sampleCfg, statusLed: 'off' })).toContain('STATUS_LED=off');
    const sh = buildLocalStartSh(sampleCfg);
    expect(sh).toContain('. /mnt/dropcam/camera.conf');
    expect(sh).toContain(
      '-b "$MAX_BITRATE" --min-bitrate "$MIN_BITRATE" -p 554 -m "$MIRROR_MODE" --status-led "$STATUS_LED"',
    );
  });

  it('keeps the WM8974 mixer and restart logic aligned with local_start.sh', () => {
    const local = readFileSync(resolve(process.cwd(), '../local_start.sh'), 'utf8');
    const generated = buildLocalStartSh();
    const restartLoop = (script: string) => {
      expect(script).toContain("set_mixer 'ALC Enable'");
      expect(script).toContain("set_mixer 'Capture PGA'");
      expect(script).toContain('mixer_reports_left=');
      return script.slice(script.indexOf('mixer_reports_left=')).replace(/^ *#.*\n/gm, '');
    };
    expect(restartLoop(generated)).toBe(restartLoop(local));
  });

  it('builds a safe UBIFS autoreflash script with VID-offset-2048 attach, ubidetach -d 0, and a hardware identity check', () => {
    const sh = buildAutoreflashScript(false, false);
    expect(sh).toContain('sha256sum -c SHA256SUMS');
    expect(sh).toContain('/usr/sbin/ubiatt2048');
    expect(sh).toContain('ubidetach -d 0 /dev/ubi_ctrl');
    expect(sh).toContain('mount -t ubifs ubi0:adc');
    expect(sh).toContain('[ -f "$MNT/hwver" ] || fail');
    expect(sh).not.toContain('flash_eraseall');
  });

  it.each([false, true])('limits default installs to Dropcam Pro, Indoor and Outdoor (dryRun=%s)', (dryRun) => {
    const guard = 'if [ "$HWVER" != "3" ] && [ "$HWVER" != "4" ] && [ "$HWVER" != "5" ]; then';
    const script = buildAutoreflashScript(false, dryRun);
    expect(script).toContain(guard);
    expect(script.indexOf(guard)).toBeLessThan(script.indexOf('# 5.'));
    const override = buildAutoreflashScript(true, dryRun);
    expect(override).not.toContain(guard);
    expect(override).toContain('[ -f "$MNT/hwver" ] || fail');
    expect(override).toContain('hwver check bypassed');
  });

  it.each([false, true])('only takes the JFFS2 path for hwver 3 volumes without a UBI header (dryRun=%s)', (dryRun) => {
    for (const override of [false, true]) {
      const sh = buildAutoreflashScript(override, dryRun);
      expect(sh).toContain('!= "UBI#" ]; then');
      expect(sh.indexOf('jffs2put check /dev/mtd9 3')).toBeLessThan(sh.indexOf('/usr/sbin/ubiatt2048'));
      expect(sh.includes('jffs2put install')).toBe(!dryRun);
    }
  });

  it.each([false, true])('resets the chip directly if the kernel reboot stalls (dryRun=%s)', (dryRun) => {
    const sh = buildAutoreflashScript(false, dryRun);
    expect(sh.match(/^ *reboot -f/gm)).toEqual(['  reboot -f']);
    expect(sh).toMatch(/reboot -f &\n  sleep 15\n  devmem 0x70170068 32 0\n  devmem 0x70170068 32 1\n/);
    // One call per partition type, after the volume has been synced.
    expect(sh.match(/sync\n(?:\n|.*log .*\n)*? *restart_camera$/gm)).toHaveLength(2);
  });

  it('rotates Dropcam Pro (hwver=3) and Indoor (hwver=4) orientation without sed and keeps the manifest valid', () => {
    const sh = buildAutoreflashScript(false);
    expect(sh).not.toMatch(/\bsed\b/);
    const func = sh.match(/^rotate_180_orientation\(\) \{\n[\s\S]*?^\}$/m)![0];
    const dir = mkdtempSync(join(tmpdir(), 'rotate-180-orientation-'));
    try {
      for (const mirrorMode of [0, 1, 2, 3] as const) {
        writeFileSync(join(dir, 'camera.conf'), buildCameraConf({ ...sampleCfg, mirrorMode }));
        writeFileSync(join(dir, 'VERSION'), '1\n');
        execFileSync('sh', ['-c', 'sha256sum VERSION camera.conf > SHA256SUMS'], { cwd: dir });
        execFileSync(
          'sh',
          [
            '-c',
            `sed() { return 127; }\nfail() { exit 1; }\n${func}\nrotate_180_orientation && cd "$PAYLOAD" && sha256sum -c SHA256SUMS`,
          ],
          { env: { ...process.env, PAYLOAD: dir } },
        );
        const want = buildCameraConf({ ...sampleCfg, mirrorMode: (3 - mirrorMode) as MirrorMode });
        expect(readFileSync(join(dir, 'camera.conf'), 'utf8')).toBe(want);
      }
    } finally {
      rmSync(dir, { recursive: true });
    }
    expect(sh.match(/^ +rotate_180_orientation$/gm)).toHaveLength(1);
    expect(sh.indexOf('\n    rotate_180_orientation')).toBeLessThan(sh.indexOf('jffs2put install'));
    expect(sh).toContain('case "$HWVER" in\n  3|4) rotate_180_orientation ;;\nesac');
    expect(sh.indexOf('case "$HWVER" in\n  3|4) rotate_180_orientation ;;\nesac')).toBeLessThan(
      sh.indexOf('# 5.'),
    );
  });

  it.each([false, true])('fails before UBI attach when mtd9 has neither UBI# nor JFFS2 data (dryRun=%s)', (dryRun) => {
    const sh = buildAutoreflashScript(false, dryRun);
    const guard = 'fail "mtd9 has neither a UBI header nor JFFS2 data; refusing to attach UBI (a blank partition would be formatted)."';
    expect(sh).toContain(guard);
    expect(sh.indexOf(guard)).toBeLessThan(sh.indexOf('/usr/sbin/ubiatt2048'));
  });

  it('installs every payload file on JFFS2 with the boot hook last', () => {
    const line = buildAutoreflashScript(false).split('\n').find((l) => l.includes('jffs2put install'))!;
    const names = [...line.matchAll(/ ([\w.]+):\d{3}/g)].map((m) => m[1]);
    expect(names).toHaveLength(11);
    expect(new Set(names).size).toBe(11);
    expect(names.at(-1)).toBe('ie_auto.sh');
  });

  it('embeds the jffs2put helper intact', async () => {
    expect(await sha256Hex(JFFS2PUT_BIN)).toBe(JFFS2PUT_SHA256);
  });

  it('builds a read-only dry-run script that writes zero bytes to flash', () => {
    const sh = buildAutoreflashScript(false, true);
    expect(sh).toContain('mount -t ubifs -o ro ubi0:adc');
    expect(sh).toContain('DRY-RUN PASSED');
    expect(sh).not.toContain('mv -f');
    expect(sh).not.toContain('.webflash.');
  });

  it('builds complete overlay entries with SHA256SUMS manifest', async () => {
    const enc = new TextEncoder();
    const { entries, manifest } = await buildOverlayEntries(sampleCfg, {
      ieAutoSh: enc.encode('#!/bin/sh\n'),
      nestRtsp: new Uint8Array([1, 2, 3, 4]),
      nestOnvif: new Uint8Array([5, 6, 7, 8]),
      dropbear: new Uint8Array([9, 10, 11, 12]),
      zImage: new Uint8Array(16),
      initrdGzip: new Uint8Array(16),
    });
    const paths = entries.map((e) => e.path);
    expect(paths).toContain('usr/sbin/ubiatt2048');
    expect(paths).toContain('usr/sbin/jffs2put');
    expect(paths).toContain('usr/bin/autoreflash.sh');
    expect(paths).toContain('payload/SHA256SUMS');
    expect(paths).toContain('payload/shadow');
    expect(paths).toContain('payload/onvif.conf');
    expect(paths).toContain('payload/camera.conf');
    expect(paths).toContain('payload/VERSION');
    expect(manifest.trim().split('\n').length).toBe(11);
  });
});

describe('Ambarella A5s WebUSB DFU loader', () => {
  it('uploads and verifies images via the ARMv6 EP1 Bulk-OUT fast loader when enabled', async () => {
    const mock = new MockUsbTransport();
    await mock.open();
    const loader = new AmbarellaLoader(mock);

    const bld = new Uint8Array(0x2500);
    bld[0] = 0x11;
    bld[1] = 0x22;
    bld[2] = 0x33;
    bld[3] = 0x44;
    const hal = new Uint8Array(0x100);
    hal[0] = 0xaa;
    const zImage = new Uint8Array(0x400);
    zImage[0] = 0xde;
    zImage[1] = 0xad;
    zImage[2] = 0xbe;
    zImage[3] = 0xef;
    const initrd = new Uint8Array(0x123);
    initrd[0] = 0x5d;
    initrd[0x122] = 0x77;

    await loader.bootLinuxFlasher({
      bld,
      hal,
      zImage,
      initrd,
      useFastBulk: true,
      skipDelays: true,
    });

    /* Verify fast bulk path ran (stub exec at 0xc0090000, bulk writes, final exec at 0xc0000000) */
    expect(mock.bulkWriteCount).toBeGreaterThan(5);
    expect(mock.execCalls).toEqual([{ addr: 0xc0090000 }, { addr: A5S_BLD_ADDR }]);

    /* Verify loaded images & jump patch in simulated RAM */
    expect(mock.memory.get(A5S_BLD_ADDR)).toBe(0x44332211);
    expect(mock.memory.get(A5S_BLD_JUMP_PATCH_ADDR)).toBe(A5S_BLD_JUMP_PATCH_INSN);
    expect(mock.memory.get(A5S_HAL_ADDR)).toBe(0x000000aa);
    expect(mock.memory.get(A5S_KERNEL_ADDR)).toBe(0xefbeadde);
    expect(mock.readBytes(A5S_INITRD_ADDR, initrd.byteLength)).toEqual(initrd);

    /* Verify ARM trampoline and ATAGS */
    expect(mock.memory.get(A5S_TRAMPOLINE_ADDR + 0x00)).toBe(0xe3a01e40);
    expect(mock.memory.get(A5S_TRAMPOLINE_ADDR + 0x04)).toBe(0xe38110c7);
    expect(mock.memory.get(A5S_TRAMPOLINE_ADDR + 0x10)).toBe(0xea001ffa);
    expect(mock.memory.get(A5S_ATAGS_ADDR + 0x04)).toBe(0x54410001);
    expect(mock.memory.get(A5S_ATAGS_ADDR + 0x0c)).toBe(0x54410009);
    const cmdlineBytes = mock.readBytes(A5S_ATAGS_ADDR + 0x10, 140);
    const cmdlineStr = new TextDecoder().decode(cmdlineBytes).split('\0')[0];
    expect(cmdlineStr).toContain('autoreflash');
    expect(cmdlineStr).toContain('initrd=0xc7000000,0x00000123');
  });

  it('supports legacy EP0 control-transfer fallback when useFastBulk is false', async () => {
    const mock = new MockUsbTransport();
    await mock.open();
    const loader = new AmbarellaLoader(mock);

    const bld = new Uint8Array(0x2500);
    bld[0] = 0x11;
    bld[1] = 0x22;
    bld[2] = 0x33;
    bld[3] = 0x44;
    const hal = new Uint8Array(0x100);
    hal[0] = 0xaa;
    const zImage = new Uint8Array(0x400);
    zImage[0] = 0xde;
    zImage[1] = 0xad;
    zImage[2] = 0xbe;
    zImage[3] = 0xef;
    const initrd = new Uint8Array(0x123);
    initrd[0] = 0x5d;
    initrd[0x122] = 0x77;

    await loader.bootLinuxFlasher({
      bld,
      hal,
      zImage,
      initrd,
      pipelineDepth: 8,
      useFastBulk: false,
      skipDelays: true,
    });

    /* Verify DDR init writes ran in exact order */
    const expectedDdrWrites = HERO2_ALT_DDR_INIT_SEQ.filter((s) => s.kind === 'write');
    expect(mock.regWrites.length).toBe(expectedDdrWrites.length);
    expect(mock.regWrites[0]).toEqual({ addr: 0x70170000, val: 0x09113000 });
    expect(mock.regWrites[mock.regWrites.length - 1]).toEqual({
      addr: 0x60004000,
      val: 0x0000000f,
    });

    /* Verify loaded images & jump patch in simulated RAM */
    expect(mock.bulkWriteCount).toBe(0);
    expect(mock.memory.get(A5S_BLD_ADDR)).toBe(0x44332211);
    expect(mock.memory.get(A5S_BLD_JUMP_PATCH_ADDR)).toBe(A5S_BLD_JUMP_PATCH_INSN);
    expect(mock.memory.get(A5S_HAL_ADDR)).toBe(0x000000aa);
    expect(mock.memory.get(A5S_KERNEL_ADDR)).toBe(0xefbeadde);
    expect(mock.readBytes(A5S_INITRD_ADDR, initrd.byteLength)).toEqual(initrd);

    /* Verify final exec jump */
    expect(mock.execCalls).toEqual([{ addr: A5S_BLD_ADDR }]);
  });

  it('automatically falls back to legacy EP0 upload when transport reports fast bulk unavailable', async () => {
    const mock = new MockUsbTransport();
    await mock.open();
    mock.canUseFastBulk = () => ({ ok: false, reason: 'USB interface could not be claimed' });
    const loader = new AmbarellaLoader(mock);
    const logs: string[] = [];

    await loader.bootLinuxFlasher({
      bld: new Uint8Array(0x2500),
      hal: new Uint8Array(0x100),
      zImage: new Uint8Array(0x400),
      initrd: new Uint8Array(0x100),
      pipelineDepth: 8,
      useFastBulk: true,
      skipDelays: true,
      onLog: (m) => logs.push(m),
    });

    expect(mock.bulkWriteCount).toBe(0);
    expect(mock.execCalls).toEqual([{ addr: A5S_BLD_ADDR }]);
    expect(logs.some((l) => l.includes('falling back to legacy EP0 upload'))).toBe(true);
  });

  it('defaults to legacy EP0 upload when useFastBulk is omitted', async () => {
    const mock = new MockUsbTransport();
    await mock.open();
    const loader = new AmbarellaLoader(mock);

    await loader.bootLinuxFlasher({
      bld: new Uint8Array(0x2500),
      hal: new Uint8Array(0x100),
      zImage: new Uint8Array(0x400),
      initrd: new Uint8Array(0x100),
      pipelineDepth: 8,
      skipDelays: true,
    });

    expect(mock.bulkWriteCount).toBe(0);
    expect(mock.execCalls).toEqual([{ addr: A5S_BLD_ADDR }]);
  });

  it('times out with an actionable error if the fast EP1 loader stalls on EXEC', async () => {
    const mock = new MockUsbTransport();
    await mock.open();
    const origControlOut = mock.controlOut.bind(mock);
    mock.controlOut = (req, val, idx, data) => {
      if (req === 0 && val === 0 && idx === 0 && data && data.byteLength === 12) {
        const view = new DataView(data.buffer, data.byteOffset, data.byteLength);
        if (view.getUint32(0, true) === 0x00010000) {
          return new Promise<void>(() => {});
        }
      }
      return origControlOut(req, val, idx, data);
    };
    const loader = new AmbarellaLoader(mock);

    await expect(
      loader.bootLinuxFlasher({
        bld: new Uint8Array(0x2500),
        hal: new Uint8Array(0x100),
        zImage: new Uint8Array(0x400),
        initrd: new Uint8Array(0x100),
        useFastBulk: true,
        fastPingTimeoutMs: 30,
        skipDelays: true,
      }),
    ).rejects.toThrow(/Fast EP1 Bulk-OUT loader jump timed out.*leave "Fast EP1 Bulk-OUT upload" unchecked/i);
  });

  it('times out with an actionable error if the fast EP1 loader stalls on PING', async () => {
    const mock = new MockUsbTransport();
    await mock.open();
    mock.bulkIn = () => new Promise<Uint8Array>(() => {});
    const loader = new AmbarellaLoader(mock);

    await expect(
      loader.bootLinuxFlasher({
        bld: new Uint8Array(0x2500),
        hal: new Uint8Array(0x100),
        zImage: new Uint8Array(0x400),
        initrd: new Uint8Array(0x100),
        useFastBulk: true,
        fastPingTimeoutMs: 30,
        skipDelays: true,
      }),
    ).rejects.toThrow(/Fast EP1 Bulk-OUT loader did not respond to PING.*leave "Fast EP1 Bulk-OUT upload" unchecked/i);
  });
});
