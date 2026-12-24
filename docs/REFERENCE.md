# Streaming options and runtime files

[local_start.sh](../local_start.sh) starts the services and applies the settings in [camera.conf](../examples/camera.conf.example). The tables show the defaults when running each program directly.

## `nest_rtsp` CLI Flags

| Flag | Default | Description |
| --- | --- | --- |
| `-w <width>` | `1920` | Video width in pixels |
| `-h <height>` | `1080` | Video height in pixels |
| `-b <bps>` | `3000000` | Target / maximum H.264 bitrate in bits/sec (`local_start.sh` uses `2200000`) |
| `--min-bitrate <bps>` | `0` | Minimum ABR floor in bits/sec (`local_start.sh` uses `600000`) |
| `--no-abr` | off | Disable AIMD adaptive bitrate and keep a fixed target bitrate |
| `-p <port>` | `554` | RTSP TCP listen port |
| `-m <0..3>` | `0` | Sensor mirror/flip (`0` normal, `1` H-flip, `2` V-flip, `3` 180-deg flip) |
| `-y <0..3>` | `2` | Bayer pattern (`2` = GR, verified for `hwver=5` AR0330 daylight color) |
| `-c <path>` | `/mnt/dropcam/onvif.conf` | Path to `user:pass` credentials file |
| `--no-auth` | off | Disable RTSP authentication (not recommended; also disables speaker) |
| `--no-ae` | off | Disable software auto-exposure / AWB loop |
| `--nv <auto\|on\|off>` | `auto` | Initial night vision mode |
| `--pro-night-vision` | off | Allow night vision on a Dropcam Pro (`hwver=3`). [Read the warning first](DROPCAM_PRO.md#night-vision-is-off-by-default). No effect on other cameras. |
| `--snapshot-interval <seconds>` | `5` | Set to `0` for on-demand snapshots only |
| `--mic` | off | Enable 8 kHz G.711 u-law microphone track (`/stream1/track2`) |
| `--speaker` | off | Enable ONVIF audio backchannel speaker track (`/stream1/track3`, requires auth) |

## `nest_onvif` CLI Flags

| Flag | Default | Description |
| --- | --- | --- |
| `-p <port>` | `80` | HTTP / SOAP listen port |
| `-r <port>` | `554` | Advertised RTSP port |
| `-i <iface>` | `wlan0` | Network interface used for IP, MAC, and WS-Discovery |
| `-c <path>` | `/mnt/dropcam/onvif.conf` | Path to `user:pass` credentials file |

## Runtime Control and Status Files

| Path on Camera | Purpose |
| --- | --- |
| `/tmp/night_vision` | Write `auto`, `on`, or `off` to change night vision mode live |
| `/tmp/night_vision.status` | Current night vision state, IR PWM level, and luma info |
| `/tmp/nest_motion.state` | Current motion detector state (`0` or `1`) read by `nest_onvif` |
| `/tmp/nest_audio.capabilities` | Active audio capability flags exported by `nest_rtsp` |
| `/tmp/snapshot.jpg` | Most recent NV12-to-JPEG snapshot (refreshed on `SIGUSR1` or ~5s interval) |
| `/tmp/rtsp.log` | `nest_rtsp` runtime log (auto-rotates to `/tmp/rtsp.log.old`) |
| `/tmp/onvif.log` | `nest_onvif` runtime log |
| `/tmp/local_start.log` | `local_start.sh` startup log |
| `/tmp/udhcpc.log` | Wi-Fi DHCP client log |

## Local Audio Details

The RTSP server uses mono G.711 u-law (`PCMU`, 8 kHz) for both the microphone and the ONVIF audio backchannel. The speaker track requires configured RTSP credentials in `/mnt/dropcam/onvif.conf` and an ONVIF backchannel negotiation. A client such as go2rtc can negotiate both tracks from the same `/stream1` URL.

`local_start.sh` reads `/mnt/dropcam/audio.mode` before launching `nest_rtsp`. Accepted values are `off`, `mic`, `speaker`, and `two-way` (default: `off`).

## Motion Events Details

The camera analyzes its own preview frames on a 48x32 cell grid, compensates for exposure changes, pauses briefly when the IR-cut filter switches, and clears motion after 2.5 seconds without movement. Events are exposed via `/onvif/events_service` (`CreatePullPointSubscription` + `PullMessages`) as both:
- `tns1:RuleEngine/CellMotionDetector/Motion` (`IsMotion`)
- `tns1:VideoSource/MotionAlarm` (`State`)
