#!/bin/sh
export PATH=/sbin:/usr/sbin:/usr/local/bin:/usr/bin:/bin

# If the user disabled the status LED, turn off the LP5521 right away on boot.
STATUS_LED=on
if [ -f /mnt/dropcam/camera.conf ]; then
  . /mnt/dropcam/camera.conf
fi
if [ "$STATUS_LED" = "off" ] || [ "$STATUS_LED" = "viewing" ]; then
  for led in /sys/class/leds/lp5521:channel*; do
    [ -d "$led" ] || continue
    printf '0\n' >"$led/brightness"
    [ "$STATUS_LED" = "off" ] && printf '0\n' >"$led/led_current"
  done
fi

# Hold the AR6233 Bluetooth core in reset (BT_RST_L, GPIO 42).
# Without stock connect configuring it, Bluetooth holds the shared WM8974 I2S
# clocks (BCLK/WS), causing corrupted mic PCM/hiss and a silent speaker.
if [ -d /sys/class/gpio ]; then
  [ -d /sys/class/gpio/gpio42 ] || echo 42 >/sys/class/gpio/export 2>/dev/null || true
  [ -w /sys/class/gpio/gpio42/direction ] && echo low >/sys/class/gpio/gpio42/direction 2>/dev/null || true
fi

# Start ONVIF Profile S + WS-Discovery daemon (port 80 + UDP 3702) once wlan0 has an IPv4 address
if [ -x /mnt/dropcam/nest_onvif ] && ! pidof nest_onvif >/dev/null; then
  (
    i=0
    while [ "$i" -lt 20 ] && ! ifconfig wlan0 2>/dev/null | grep -q 'inet addr:'; do
      sleep 1
      i=$((i + 1))
    done
    while true; do
      /mnt/dropcam/nest_onvif -p 80 -r 554 -i wlan0 -c /mnt/dropcam/onvif.conf >/tmp/onvif.log 2>&1
      sleep 2
    done
  ) &
fi

# Report each control once until it recovers. Limit reports even if it
# alternates between success and failure on every RTSP restart.
mixer_reports_left=10
mixer_failures=
set_mixer() {
  [ -n "$2" ] || return 0
  case "$mixer_reports_left:$previous_mixer_failures" in
    0:*|*"|$1|"*)
      amixer -q sset "$1" "$2" 2>/dev/null && return 0
      ;;
    *)
      amixer -q sset "$1" "$2" && return 0
      mixer_reports_left=$((mixer_reports_left - 1))
      if [ "$mixer_reports_left" = 0 ]; then
        echo "Suppressing further mixer errors until local_start.sh restarts" >&2
      fi
      ;;
  esac
  mixer_failures="$mixer_failures|$1|"
}

# Start RTSP with the audio directions enabled for this installation.
while true; do
  # The stock filesystem has a static /dev/iav node before its driver loads.
  if ! grep -qw iav /proc/devices; then
    if ! /usr/local/bin/init.sh --ar0330 >/tmp/nest-encoder-init.log 2>&1; then
      sleep 2
      continue
    fi
  fi
  set --
  USE_MIC=0
  USE_SPEAKER=0
  case "$(cat /mnt/dropcam/audio.mode 2>/dev/null)" in
    mic) set -- --mic; USE_MIC=1 ;;
    speaker) set -- --speaker; USE_SPEAKER=1 ;;
    two-way) set -- --mic --speaker; USE_MIC=1; USE_SPEAKER=1 ;;
  esac
  # Load user-specific orientation/bitrate/audio overrides if present (preserved across updates).
  MIRROR_MODE=3
  MAX_BITRATE=2200000
  MIN_BITRATE=600000
  STATUS_LED=on
  MIC_ALC=on
  MIC_BOOST=on
  MIC_GAIN=32
  SPEAKER_PCM=255
  SPEAKER_VOL=57
  EXTRA_RTSP_ARGS=""
  if [ -f /mnt/dropcam/camera.conf ]; then
    . /mnt/dropcam/camera.conf
  fi
  previous_mixer_failures=$mixer_failures
  mixer_failures=
  if command -v amixer >/dev/null 2>&1; then
    if [ "$USE_MIC" = 1 ]; then
      set_mixer 'ALC Enable' "$MIC_ALC"
      set_mixer 'Capture Boost(+20dB)' "$MIC_BOOST"
      set_mixer 'Capture PGA' "$MIC_GAIN"
    fi
    if [ "$USE_SPEAKER" = 1 ]; then
      # Stock boot defaults leave PCM=215 (-20 dB) and Speaker=37 (-20 dB).
      set_mixer 'PCM' "$SPEAKER_PCM"
      set_mixer 'Speaker' "$SPEAKER_VOL"
    fi
  fi
  # ABR scales MIN_BITRATE..MAX_BITRATE with Wi-Fi headroom.
  /mnt/dropcam/nest_rtsp -w 1920 -h 1080 -b "$MAX_BITRATE" --min-bitrate "$MIN_BITRATE" -p 554 -m "$MIRROR_MODE" --status-led "$STATUS_LED" $EXTRA_RTSP_ARGS "$@" >/dev/null 2>&1
  sleep 2
done
