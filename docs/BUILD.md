# Build and deploy nest-cam-local

For a first installation, use the [browser installer](../README.md#first-installation). To change the camera software, build the ARM binaries below. To work only on the browser interface, [use the release binaries](#run-the-webusb-installer-locally).

The stock boot script runs [ie_auto.sh](../ie_auto.sh) from the writable UBIFS volume at `/mnt/dropcam`. It sets up networking and SSH. [local_start.sh](../local_start.sh) reads the camera settings and starts the RTSP and ONVIF services. The read-only system partition stays in place.

**Keep the existing UBIFS volume on `mtd9`.** The older Dropcam-Rooter workflow erases this partition and writes JFFS2. Running it on these Nest cameras can destroy factory calibration data.

The Dropcam Pro keeps its settings on JFFS2, which the installer's RAM kernel can't mount. [jffs2put.c](../web/firmware/jffs2put.c) adds files to empty blocks on that partition. After changing it, run `python3 tests/test_jffs2put.py` and `web/firmware/build.sh`.

## Build the camera binaries

Run these commands from the repository root on Debian or Ubuntu.

```bash
sudo apt update
sudo apt install build-essential gcc-arm-linux-gnueabi binutils-arm-linux-gnueabi \
  libc6-dev-armel-cross git curl python3 python3-venv openssh-client
```

The camera uses ARMv6 soft-float and glibc 2.13. The build links against libraries from the camera to avoid requiring newer glibc symbols. Choose one source for those libraries.

### From an installed camera

Set `CAMERA_IP` to your camera's address. This copies the five required libraries over SSH without needing an SFTP server.

```bash
CAMERA_IP=192.168.1.50
ROOTFS="$PWD/workspace/rootfs"
mkdir -p "$ROOTFS"
ssh "root@$CAMERA_IP" 'cd / && tar -cf - lib/ld-2.13.so lib/libc-2.13.so lib/libcrypt-2.13.so lib/libutil-2.13.so usr/lib/libasound.so.2.0.0' |
  tar -xf - -C "$ROOTFS"
```

### From a root filesystem backup

If you already have an image of the active root filesystem, put it at `backups/bak_stock.bin`. The active slot can be `mtd6` or `mtd8`. Check `/proc/cmdline` and `/proc/mtd` on the camera to identify it. The configuration partition `mtd9` does not contain these libraries.

```bash
python3 -m venv workspace/ubi-venv
workspace/ubi-venv/bin/pip install ubi_reader
workspace/ubi-venv/bin/ubireader_extract_files -o workspace/bak_extracted backups/bak_stock.bin
find "$PWD/workspace/bak_extracted" -type d -name rootfs
```

Set `ROOTFS` to the absolute path of the extracted `rootfs` directory printed above.

### Compile and package

In the same shell, run the following commands. The Dropbear helper downloads its source unless you set `DROPBEAR_SRC` to an extracted source directory.

```bash
make -C nest_rtsp ROOTFS="$ROOTFS"
make -C nest_onvif ROOTFS="$ROOTFS"
./dropbear/build.sh "$ROOTFS"
./scripts/build-update-bundle.sh
```

Upload the resulting `nest-cam-local-update-*.tar.gz` using the [local updater](../README.md#update-an-installed-camera).

For faster testing, run `./scripts/deploy.sh "root@$CAMERA_IP" --restart` to replace the binaries and restart streaming and ONVIF. Use `--reboot` for boot script or SSH changes. Check the repository root first. The deploy script also uploads any local `onvif.conf`, `camera.conf` and `audio.mode` files, replacing those settings on the camera.

## Run the WebUSB installer locally

Use Node.js 22, npm, Bash, Python 3 and Git. Start at the repository root. If you skipped compilation, use the GitHub CLI to download the three binaries for the checked-out release. Skip this block if you built them above.

```bash
tag="v$(cat VERSION)"
gh release download "$tag" -p nest_rtsp -D nest_rtsp
gh release download "$tag" -p nest_onvif -D nest_onvif
gh release download "$tag" -p dropbear -D dropbear
```

Fetch the RAM kernel and initial filesystem, then stage the assets and start Vite. The [Pages workflow](../.github/workflows/pages.yml) records the upstream revision and checksums used by the hosted installer.

```bash
git clone https://github.com/evilwombat/gopro-usb-tools.git workspace/gopro-usb-tools
git -C workspace/gopro-usb-tools checkout d1aa2bdf33710c79613a8cc461deebd88bac7ef9
./scripts/prepare-web-assets.sh workspace/gopro-usb-tools
cd web
npm ci
npm test
npm run dev
```

Open the localhost URL printed by Vite. Choose **Simulate (No Hardware)** to exercise the interface. For a static build, run `npm run build` from `web/` and serve `web/dist/` over HTTPS or localhost. Rerun the asset preparation script after changing camera binaries or boot scripts.
