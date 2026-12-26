# Test the Dropcam Pro beta

> **Experimental.** One tester has [installed this on a never-rooted Dropcam Pro](https://github.com/hcampbell98/nest-cam-local/pull/11#issuecomment-8104241695) with working Wi-Fi, RTSP, microphone, and web updates. Speaker output and night vision haven't been tested on a Pro yet. Only use a camera you can afford to lose.

The Dropcam Pro (`hwver=3`) has the same AR0330 sensor, WM8974 audio codec and AR6233 Wi-Fi chip as the first-generation Nest Cam Indoor and Outdoor. Its settings partition and night vision wiring are different. The Dropcam HD (`hwver` 1 and 2) has a different sensor and isn't supported.

## Install

1. Download `nest-cam-local-web-flasher-1.3.0-local-rc3.zip` from the [prerelease](https://github.com/hcampbell98/nest-cam-local/releases/tag/v1.3.0-local-rc3) and unzip it. The hosted installer doesn't support the Pro yet.
2. In that folder, run `python3 -m http.server 8000 --bind 127.0.0.1` (`py -m http.server 8000 --bind 127.0.0.1` on Windows).
3. Open `http://localhost:8000` in desktop Chrome, Edge or Brave.
4. Unplug the camera. Hold its boot button while connecting it to the computer, then release it after two seconds. On Dropcams the button is usually behind a pinhole in the back of the case. The LED stays dark.
5. Follow the installer. **Run it once with Read-only dry-run selected** in Advanced Options. The page can't see the result, so wait two minutes and run `ping 10.9.9.1`. If there's no reply, the camera has rebooted. If it replies, [read the log](#if-the-camera-doesnt-reboot) before you continue.
6. Reconnect in boot mode, clear the dry-run option and flash. Check the result the same way. A finished install says `Installed all files`. Then find the camera in your router's device list. The status light is on by default (blue on the Pro) and can be changed in the installer or with `STATUS_LED` (`on`, `viewing`, or `off`) in `/mnt/dropcam/camera.conf`. Leave **Allow unverified hardware revisions** clear. Start with audio set to **Off**. Pick **Normal** if the camera is upright (the installer rotates the picture for the Pro).

The installer adds its files to empty flash blocks and leaves blocks that hold your existing files alone. The new files take effect when the last page is written, so an interruption before then leaves the original setup in place. It replaces an existing Dropcam-Rooter or Droprcam startup hook. It doesn't make a backup.

## Update

**If you're upgrading from 1.3.0-local-rc1, don't use Check for Updates.** rc1 wrongly offers older 1.2.x releases, which don't support the Pro. Download `nest-cam-local-update-1.3.0-local-rc3.tar.gz` directly from the [prerelease](https://github.com/hcampbell98/nest-cam-local/releases/tag/v1.3.0-local-rc3) and upload it at `http://CAMERA_IP/update`. From rc2 onward, Check for Updates handles release candidates properly and the Pro refuses bundles older than 1.3.0.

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

## Night vision is off by default

The Pro switches its infrared filter with different pins from the Nest cameras. The pins and pulse come from [Droprcam](https://github.com/weegeeday/Droprcam/pull/1), and we haven't confirmed the polarity. The wrong polarity could leave the filter coil powered.

Test everything else first. To try it, stay with the camera and set this in `/mnt/dropcam/camera.conf`, then run `killall nest_rtsp`:

```sh
EXTRA_RTSP_ARGS="--pro-night-vision --nv off"
```

Run `echo on > /tmp/night_vision`, then `echo off > /tmp/night_vision`. You should hear one short click each time. If the filter doesn't move, the picture stays pink, or the camera gets unusually warm, unplug it, remove the option and report what happened.

## If the camera doesn't reboot

The camera stays available over USB at `10.9.9.1`. Set your computer's USB network adapter to `10.9.9.2` with netmask `255.255.255.0`, then run:

```sh
telnet 10.9.9.1
cat /tmp/install.log /tmp/install_error.log
```

`DRY-RUN PASSED` or `Installed all files` means it worked. Unplug the camera and plug it back in.

`not enough empty flash blocks` means the partition is too full to install without erasing data. Report the full line. If the log says the flash state is unknown, leave the camera plugged in and ask for help on the pull request.

## Go back

Connect with `ssh root@CAMERA_IP`, or over USB with `ssh root@192.168.75.2`. Run `rm /mnt/dropcam/ie_auto.sh && sync`, then unplug the camera and plug it back in. The stock software starts again. The Wi-Fi settings and root password you entered stay in place.
