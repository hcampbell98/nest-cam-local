# Test the Dropcam Pro beta

> **Verified on hardware.** Dry run, WebUSB install, Wi-Fi, stable RTSP, microphone, two-way speaker, night vision, status light (`on` and `viewing`), and web updates have all been [verified on a never-rooted Dropcam Pro](https://github.com/hcampbell98/nest-cam-local/pull/11#issuecomment-8106330307).

The Dropcam Pro (`hwver=3`) has the same AR0330 sensor, WM8974 audio codec and AR6233 Wi-Fi chip as the first-generation Nest Cam Indoor and Outdoor. Its settings partition and night vision wiring are different. The Dropcam HD (`hwver` 1 and 2) has a different sensor and isn't supported.

## Install

1. Download `nest-cam-local-web-flasher-1.3.0-local-rc4.zip` from the [prerelease](https://github.com/hcampbell98/nest-cam-local/releases/tag/v1.3.0-local-rc4) and unzip it. The hosted installer doesn't support the Pro yet.
2. In that folder, run `python3 -m http.server 8000 --bind 127.0.0.1` (`py -m http.server 8000 --bind 127.0.0.1` on Windows).
3. Open `http://localhost:8000` in desktop Chrome, Edge or Brave.
4. Unplug the camera. Hold its boot button while connecting it to the computer, then release it after two seconds. On Dropcams the button is usually behind a pinhole in the back of the case. The LED stays dark.
5. Follow the installer. **Run it once with Read-only dry-run selected** in Advanced Options. The page can't see the result, so wait two minutes and run `ping 10.9.9.1`. If there's no reply, the camera has rebooted. If it replies, [read the log](#if-the-camera-doesnt-reboot) before you continue.
6. Reconnect in boot mode, clear the dry-run option and flash. Check the result the same way. A finished install says `Installed all files`. Then find the camera in your router's device list. The status light is on by default (blue on the Pro) and can be changed in the installer or with `STATUS_LED` (`on`, `viewing`, or `off`) in `/mnt/dropcam/camera.conf`. Leave **Allow unverified hardware revisions** clear. Start with audio set to **Off**. Pick **Normal** if the camera is upright (the installer rotates the picture for the Pro).

The installer adds its files to empty flash blocks and leaves blocks that hold your existing files alone. The new files take effect when the last page is written, so an interruption before then leaves the original setup in place. It replaces an existing Dropcam-Rooter or Droprcam startup hook. It doesn't make a backup.

## Update

**If you're upgrading from 1.3.0-local-rc1, don't use Check for Updates.** rc1 wrongly offers older 1.2.x releases, which don't support the Pro. Download `nest-cam-local-update-1.3.0-local-rc4.tar.gz` directly from the [prerelease](https://github.com/hcampbell98/nest-cam-local/releases/tag/v1.3.0-local-rc4) and upload it at `http://CAMERA_IP/update`. From rc2 onward, Check for Updates handles release candidates properly and the Pro refuses bundles older than 1.3.0.

The camera's IP address can change when it restarts. If the update page stops responding, look for the new address in your router's device list.

## What to report

Comment on the pull request linked from the prerelease with:

- The model number, and whether the camera was already rooted
- Whether the dry run and the installation completed
- Whether it joined Wi-Fi, and stayed connected for an hour
- Whether `rtsp://CAMERA_IP:554/stream1` plays, with a snapshot from `http://CAMERA_IP/snapshot.jpg`
- Whether colors and orientation look right, and which orientation you picked in the installer
- Whether microphone audio works after setting `/mnt/dropcam/audio.mode` to `mic`

Remove Wi-Fi names, passwords and serial numbers from anything you post.

If the picture is upside down, set `MIRROR_MODE=3` in `/mnt/dropcam/camera.conf`, or `0` if it's already `3`. On the tester's Pro, `3` was upright. Then unplug the camera and plug it back in. Changing `local_start.sh` has no effect.

If the colors are wrong, set `EXTRA_RTSP_ARGS="-y 1"` in `/mnt/dropcam/camera.conf` and run `killall nest_rtsp`. Try `-y 0` and `-y 3` as well, and report which one looks right.

## Night vision

Night vision is enabled by default (`--nv auto`) on the Dropcam Pro using GPIO 88/89 for the IR cut filter and GPIO 16 + PWM for the IR LEDs. You can switch it manually over SSH with `echo on > /tmp/night_vision`, `echo off > /tmp/night_vision`, or `echo auto > /tmp/night_vision`, or disable it in `/mnt/dropcam/camera.conf` with `EXTRA_RTSP_ARGS="--nv off"`.

## If the camera doesn't reboot

The camera stays available over USB at `10.9.9.1`. Set your computer's USB network adapter to `10.9.9.2` with netmask `255.255.255.0`, then run:

```sh
telnet 10.9.9.1
cat /tmp/install.log /tmp/install_error.log
```

On Windows 10/11, the Linux USB Ethernet gadget (`VID_0525&PID_A4A2`) is often bound silently as **USB Serial Device (COMx)** under **Ports (COM & LPT)** in Device Manager rather than under Network Adapters. Right-click that COM device, choose **Update driver -> Browse my computer for drivers -> Let me pick from a list -> Network adapters -> Microsoft -> Remote NDIS Compatible Device** (or **USB RNDIS6 Adapter**), then configure `10.9.9.2` / `255.255.255.0`.

If the camera joins Wi-Fi and answers ping after a power cycle, but SSH, HTTP, RTSP, and USB Ethernet are all unreachable, the installer likely stopped before modifying flash and the camera is still booting stock firmware. Run a **Read-only dry-run**, leave the camera plugged in, and read `/tmp/install.log` and `/tmp/install_error.log` over `10.9.9.1`.

`DRY-RUN PASSED` or `Installed all files` means it worked. Unplug the camera and plug it back in.

`not enough empty flash blocks` means the partition is too full to install without erasing data. Report the full line. If the log says the flash state is unknown, leave the camera plugged in and ask for help on the pull request.

## Go back

Connect with `ssh root@CAMERA_IP`, or over USB with `ssh root@192.168.75.2`. Run `rm /mnt/dropcam/ie_auto.sh && sync`, then unplug the camera and plug it back in. The stock software starts again. The Wi-Fi settings and root password you entered stay in place.
