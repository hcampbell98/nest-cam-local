# nest-cam-local

Use a first-generation Nest Cam Indoor or Outdoor with a local video recorder. The camera streams 1080p H.264 over RTSP and provides ONVIF discovery, motion events, snapshots and night vision controls. Once installed, it runs on your network without a Nest account or internet connection.

**[Open the USB installer](https://hcampbell98.github.io/nest-cam-local/)** · [Connect a recorder](docs/NVR_SETUP.md) · [Update an installed camera](#update-an-installed-camera) · [Troubleshooting](docs/TROUBLESHOOTING.md)

## Which cameras work?

| Camera | Hardware | What people have tested |
| --- | --- | --- |
| Nest Cam Outdoor, first generation (wired) | `hwver=5` | Original development model. [UniFi Protect and night vision](https://github.com/hcampbell98/nest-cam-local/issues/1) and [microphone capture on two units](https://github.com/hcampbell98/nest-cam-local/issues/6#issuecomment-7661672200). |
| Nest Cam Indoor, first generation (2015, A0005) | `hwver=4` | [Video, microphone and motion events on a HiLook DVR, plus two-way audio through go2rtc and Home Assistant](https://github.com/hcampbell98/nest-cam-local/issues/6#issuecomment-7499628986). |
| Dropcam Pro | `hwver=3` | Experimental. [Video and microphone on one camera](https://github.com/hcampbell98/nest-cam-local/pull/11#issuecomment-8057284898), with some bugs. [Read the beta guide first](docs/DROPCAM_PRO.md). |

The installer accepts these revisions by default. Leave **Allow unverified hardware revisions** unchecked.

All three models use the Ambarella A5s. The [Nest Cam IQ Outdoor and first-generation Nest Doorbell](https://github.com/hcampbell98/nest-cam-local/issues/1#issuecomment-7245447663) are incompatible. Other Nest and Dropcam models are unverified.

## First installation

You'll need a computer with desktop Chrome, Edge or Brave, a direct USB data connection and a WPA2 Wi-Fi network. A 2.4 GHz network is a good starting point. The browser handles the installation without a local build.

The installer writes to the camera's configuration volume and disables the stock Nest cloud client. Plan to use a local viewer or recorder afterwards. Opening the Outdoor enclosure can damage the antenna leads or compromise the weather seal. Test the stream before remounting it outdoors.

### 1. Connect the camera over USB

Open the [WebUSB installer](https://hcampbell98.github.io/nest-cam-local/) and unplug the camera. To preview the workflow without a camera, choose **Simulate (No Hardware)**.

**Outdoor only** — Lift the black front cover with a thin shim. Remove the four Phillips screws and gently lift the clear inner cap. Keep the antenna leads around the rim attached. The small button at the top edge of the board puts the camera into USB boot mode (DFU).

| Outdoor enclosure | Outdoor DFU button |
| --- | --- |
| ![Clear cap, infrared ring and circuit board inside the Outdoor camera](docs/images/teardown-internals.jpg) | ![Small push button on the top edge of the Outdoor board](docs/images/dfu-button.jpg) |

**Indoor A0005** (community-reported via [#13](https://github.com/hcampbell98/nest-cam-local/issues/13)) — Unscrew the four small Phillips screws and disconnect the white Wi-Fi antenna wire from the board so the clear inner cap opens completely. Gently twist the PCB left and right to detach it from the thermal pads, then flip the board over to access the reset/DFU button on the underside. After flashing (with USB unplugged), carefully reattach the PCB to the thermal pads, press the white Wi-Fi antenna connector back onto the board until it clicks, replace the cap, and reinstall the screws.

Hold the DFU button while plugging the camera into the computer. Release it after two seconds. The LED stays dark. Click **Connect Camera**, select the Ambarella USB device (`4255:0001`), then click **Continue**.

### 2. Configure and install

1. Enter the Wi-Fi name and password. Choose an **ONVIF / RTSP** username and password for viewing, recording and updates. Set a separate **Root SSH Password** for administration.
2. Choose **Normal** for an upright camera or **180°** for an upside-down mount. The installer accounts for the Indoor A0005's rotated sensor automatically. Audio defaults to **Off**. Select **Mic only** for sound with video, or **Two-way** for a client that supports talkback.
3. Use the download link in the installer to get GoPro Hero2 v312 (`HD2-firmware.bin`). Select the file and wait for **Verified**. The browser extracts two components needed to start the installer in memory. It doesn't install GoPro firmware on the camera.
4. Click **Flash Camera**. Keep USB power connected through the reboot, even after the USB device disappears. When the installer finishes, wait for the camera to join your network before unplugging it (if it stays unresponsive after a minute, unplug and replug USB).

For a read-only test, select **Read-only dry-run** in Advanced Options before step 4. The camera attempts to mount its configuration volume without writing changes. To install afterwards, reconnect in DFU mode and repeat with dry-run off.

### 3. Check the picture and add a recorder

Find the camera in your router's DHCP leases. Reserve its address so your recorder can reconnect after a reboot. Replace `CAMERA_IP` below with that address and use the **ONVIF / RTSP** credentials.

| To test | Where to connect |
| --- | --- |
| Still image | Open `http://CAMERA_IP/snapshot.jpg` in a browser. |
| Live video | In VLC, open the network stream `rtsp://CAMERA_IP:554/stream1` and sign in when prompted. |
| ONVIF | Add the camera by IP on port `80`, or enter `http://CAMERA_IP/onvif/device_service`. |

For clients that require credentials in the URL, use `rtsp://USER:PASSWORD@CAMERA_IP:554/stream1`. Percent-encode special characters in the username and password. Keep camera services on a trusted network. HTTP and RTSP traffic is unencrypted.

In **UniFi Protect**, enable **Discover Third-Party Cameras** under **Settings → System → Advanced**, then adopt the camera from **UniFi Devices**. If discovery fails, enter the address and port manually.

See the [recorder setup guide](docs/NVR_SETUP.md) for UniFi Protect, Frigate, Home Assistant and go2rtc, including two-way audio and [example configurations](examples/).

## Update an installed camera

1. Download `nest-cam-local-update-*.tar.gz` from the [latest release](https://github.com/hcampbell98/nest-cam-local/releases/latest). Leave it compressed. For a Dropcam Pro, use a [1.3.0 or later bundle](docs/DROPCAM_PRO.md#update) instead.
2. Open `http://CAMERA_IP/update` on your local network and use the ONVIF / RTSP credentials.
3. Select the archive and click **Upload & Install**. Keep the camera powered until services restart, then check the snapshot again.

The local updater preserves Wi-Fi, passwords, orientation, bitrate and audio settings. Running the USB installer again replaces those settings.

## Troubleshooting

| Symptom | First check |
| --- | --- |
| Camera missing from the USB picker | Use a data cable and a direct port. Repeat the button sequence. On Linux, follow the installer's USB permissions instructions and reconnect. |
| Upload stalls at the fast loader | Reconnect in DFU mode, click **Connect Camera**, and leave **Fast EP1 Bulk-OUT upload** unchecked under **Advanced Options** (older builds enabled it by default). [Reported workaround](https://github.com/hcampbell98/nest-cam-local/issues/1). |
| No Wi-Fi address after installation | Check the SSID and WPA2 settings. If the startup script runs, try [USB Ethernet recovery](docs/TROUBLESHOOTING.md). |
| Video drops out after mounting | Try RTSP over TCP so the camera can adapt its bitrate. Check Wi-Fi signal and the Outdoor antenna connection. |
| No audio | Check the selected audio mode and client support. For hiss or gaps on older builds, [update first](#update-an-installed-camera). |

For logs, USB recovery and audio diagnostics, see [Troubleshooting](docs/TROUBLESHOOTING.md).

## Configuration and development

Connect with `ssh root@CAMERA_IP` using the SSH password. Settings live in `/mnt/dropcam`. Edit [camera.conf](examples/camera.conf.example) for orientation, bitrate and mixer levels, or [audio.mode](examples/audio.mode.example) for `off`, `mic`, `speaker` or `two-way`. Reboot to apply changes.

- [Build the camera software, run the flasher locally or deploy over SSH](docs/BUILD.md)
- [Streaming options and runtime files](docs/REFERENCE.md)
- [Boot and streaming diagram](docs/images/architecture.svg)

The project uses [gopro-usb-tools](https://github.com/evilwombat/gopro-usb-tools) and [Dropbear SSH](https://matt.ucc.asn.au/dropbear/dropbear.html), and builds on [Dropcam-Rooter](https://github.com/weegeeday/Dropcam-Rooter) and [Kris Brosch's Dropcam research](https://blog.includesecurity.com/2014/04/reversing-the-dropcam-part-2-rooting-your-dropcam/). Thanks to everyone who tested cameras and shared fixes in the [issue tracker](https://github.com/hcampbell98/nest-cam-local/issues?q=is%3Aissue).
