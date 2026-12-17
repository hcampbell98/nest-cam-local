#!/usr/bin/env python3
import base64
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
from urllib.parse import urljoin


ROOT = Path(__file__).resolve().parents[1]
USER, PASSWORD, REALM, NONCE = "admin", "test-only-password", "NestCamOutdoor", "local-test-nonce"
URL, PATH = "rtsp://192.0.2.10/stream1", "/stream1"

# Run the production request handler. Capture outgoing RTSP replies in memory
# so the tests can run without the camera encoder or any network permissions.
HARNESS = r'''
#include <sys/socket.h>
#include <stdio.h>

static ssize_t capture_send(int fd, const void *buf, size_t size, int flags) {
    (void)fd;
    (void)flags;
    return fwrite(buf, 1, size, stdout);
}

#define send capture_send
#define main camera_main
#include SOURCE
#undef main
#undef send

void audio_stop_playback(void) {}

int main(int argc, char **argv) {
    char request[4096];
    size_t size = 0;
    strcpy(g_auth_user, "admin");
    strcpy(g_auth_pass, "test-only-password");
    strcpy(g_rtsp_nonce, "local-test-nonce");
    rtsp_client_t client = {0};
    bool udp = false, enable_mic_after_describe = false;
    for (int i = 1; i < argc; ++i) {
        if (strcmp(argv[i], "--audio") == 0) g_audio_caps = AUDIO_CAPTURE | AUDIO_PLAYBACK;
        else if (strcmp(argv[i], "--mic") == 0) g_audio_caps = AUDIO_CAPTURE;
        else if (strcmp(argv[i], "--udp") == 0) udp = true;
        else if (strcmp(argv[i], "--enable-mic-after-describe") == 0) enable_mic_after_describe = true;
        else return 2;
    }
    if (udp) {
        /* Supply the IPv4 peer used by UDP SETUP. Replies still go to stdout. */
        struct sockaddr_in peer = {.sin_family = AF_INET, .sin_port = htons(9)};
        peer.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        client.fd = socket(AF_INET, SOCK_DGRAM, 0);
        if (client.fd < 0 || connect(client.fd, (struct sockaddr *)&peer, sizeof(peer)) < 0)
            return 2;
    }
    while (sizeof(request) - size > 1 && fgets(request + size, sizeof(request) - size, stdin)) {
        size += strlen(request + size);
        if (size >= 4 && memcmp(request + size - 4, "\r\n\r\n", 4) == 0) {
            handle_rtsp_request(&client, request, -1);
            if (enable_mic_after_describe && strncmp(request, "DESCRIBE ", 9) == 0)
                g_audio_caps |= AUDIO_CAPTURE;
            fflush(stdout);
            size = 0;
        }
    }
    return size == 0 ? 0 : 2;
}
'''


def md5(text):
    return hashlib.md5(text.encode()).hexdigest()


def digest(uri, *, user=USER, password=PASSWORD, realm=REALM, nonce=NONCE,
           qop=None, method="DESCRIBE", signed_uri=None, quote=True):
    ha1 = md5(f"{user}:{realm}:{password}")
    ha2 = md5(f"{method}:{uri if signed_uri is None else signed_uri}")
    fields = f"{ha1}:{nonce}"
    qop_header = ""
    if qop:
        fields += f":00000001:test-cnonce:{qop}"
        qop_header = f', qop={qop}, nc=00000001, cnonce="test-cnonce"'
    response = md5(f"{fields}:{ha2}")
    uri_value = f'"{uri}"' if quote else uri
    return (f'Digest username="{user}", realm="{realm}", nonce="{nonce}", '
            f'uri={uri_value}, response="{response}"{qop_header}')


def basic(password):
    return "Basic " + base64.b64encode(f"{USER}:{password}".encode()).decode()


def check(executable, name, url, auth, expected, *, method="DESCRIBE", headers=""):
    request = f"{method} {url} RTSP/1.0\r\nCSeq: 1\r\n{headers}"
    if auth:
        request += f"Authorization: {auth}\r\n"
    reply = subprocess.check_output([executable], input=(request + "\r\n").encode())
    status = reply.split(b"\r\n", 1)[0]
    assert status.startswith(f"RTSP/1.0 {expected} ".encode()), (name, status)
    print(f"{name} -> {expected}")


def compile_handler(source, harness, executable):
    apple_linker = ["-Wl,-dead_strip"] if os.uname().sysname == "Darwin" else ["-Wl,--gc-sections"]
    subprocess.run([
        os.environ.get("CC", "cc"), "-std=gnu99", "-O1", "-ffunction-sections", "-fdata-sections",
        *apple_linker, f'-DSOURCE="{source}"', "-I", str(ROOT / "nest_rtsp"),
        str(harness), "-o", str(executable),
    ], check=True)


def exchange(handler, cseq, method, url, auth, expected, headers=()):
    request = [f"{method} {url} RTSP/1.0", f"CSeq: {cseq}", *headers]
    if auth:
        request.append(f"Authorization: {auth}")
    handler.stdin.write(("\r\n".join(request) + "\r\n\r\n").encode())
    handler.stdin.flush()
    status = handler.stdout.readline().split()
    assert status[:2] == [b"RTSP/1.0", str(expected).encode()], (method, status)
    fields = {}
    for line in handler.stdout:
        if line == b"\r\n":
            break
        key, value = line.decode().split(":", 1)
        fields[key.lower()] = value.strip()
    return fields, handler.stdout.read(int(fields.get("content-length", 0)))


def check_dialog(executable, name, steps, udp=False, options=(), mic_advertised=None):
    transports = ("RTP/AVP;unicast;client_port=30000-30001", "RTP/AVP;unicast;client_port=30002-30003") if udp else (
        "RTP/AVP/TCP;unicast;interleaved=0-1", "RTP/AVP/TCP;unicast;interleaved=2-3")
    session = None
    statuses = []
    with subprocess.Popen([executable, *options] + (["--udp"] if udp else []), stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as handler:
        try:
            for cseq, (method, url, auth, expected) in enumerate(steps, start=1):
                headers = []
                if method == "SETUP":
                    transport = transports[url.endswith("/track2")]
                    headers.append(f"Transport: {transport}")
                if session:
                    headers.append(f"Session: {session}")
                fields, body = exchange(handler, cseq, method, url, auth, expected, headers)
                statuses.append(expected)
                if method == "DESCRIBE" and expected == 200:
                    assert any(line.startswith(b"a=control:") and line.endswith(b"track1") for line in body.splitlines())
                    if mic_advertised is not None:
                        assert (f"a=control:{URL}/track2".encode() in body.splitlines()) == mic_advertised
                if method == "SETUP" and expected == 200:
                    new_session = fields["session"].split(";", 1)[0]
                    assert new_session and fields["transport"].startswith(transport)
                    assert session is None or session == new_session
                    session = new_session
        finally:
            handler.stdin.close()
    assert handler.returncode == 0
    print(f"{name} -> {' / '.join(map(str, statuses))}")


def advertised_controls(executable, expected_play, *, udp=False, audio=False, userinfo=False):
    options = ["--udp"] if udp else (["--audio"] if audio else [])
    url = URL.replace("://", "://test:dummy@") if userinfo else URL
    with subprocess.Popen([executable, *options], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as handler:
        try:
            extras = ["Require: www.onvif.org/ver20/backchannel"] if audio else []
            fields, sdp = exchange(handler, 1, "DESCRIBE", url, digest(PATH), 200, extras)
            base = fields["content-base"]
            controls = [line.split(":", 1)[1] for line in sdp.decode().splitlines() if line.startswith("a=control:")]
            assert controls[0] == "*" and len(controls) == (4 if audio else 2)
            tracks = [urljoin(base, control) for control in controls[1:]]
            assert tracks == [URL + f"/track{i}" for i in range(1, len(controls))]
            assert b"dummy@" not in sdp and "dummy@" not in base
            assert base == (URL if expected_play == 200 else URL + "/")
            transport = "RTP/AVP;unicast;client_port=30000-30001" if udp else "RTP/AVP/TCP;unicast;interleaved=0-1"
            fields, _ = exchange(handler, 2, "SETUP", tracks[0], digest(PATH, method="SETUP"), 200,
                                 ["Transport: " + transport])
            session = ["Session: " + fields["session"].split(";", 1)[0]]
            exchange(handler, 3, "PLAY", base, digest(PATH, method="PLAY"), expected_play, session)
            if expected_play == 200:
                exchange(handler, 4, "GET_PARAMETER", base, digest(PATH, method="GET_PARAMETER"), 200, session)
                exchange(handler, 5, "PLAY", URL + "/", digest(PATH, method="PLAY"), 401, session)
        finally:
            handler.stdin.close()
    assert handler.returncode == 0
    print(f"SDP-derived video SETUP 200, PLAY {expected_play}, udp={udp}, audio={audio}, userinfo={userinfo}")


def live555_regressions(candidate):
    for base, udp in ((URL, False), (URL.replace(PATH, ":554" + PATH), True)):
        if udp and os.environ.get("TEST_TCP_ONLY") == "1":
            print("Skipping UDP by request")
            continue
        track1, track2 = base + "/track1", base + "/track2"
        describe = ("DESCRIBE", base, digest(base), 200)
        signed_setup = digest(base, method="SETUP")
        auth_video = ("SETUP", track1, signed_setup, 200)
        auth_audio = ("SETUP", track2, signed_setup, 200)
        for label, video, mic in (
            ("LIVE555 aggregate URL", auth_video, auth_audio),
            ("Exact track URLs (go2rtc/FFmpeg)", ("SETUP", track1, digest(track1, method="SETUP"), 200),
             ("SETUP", track2, digest(track2, method="SETUP"), 200)),
            ("HiLook aggregate path", ("SETUP", track1, digest(PATH, method="SETUP"), 200),
             ("SETUP", track2, digest(PATH, method="SETUP"), 200)),
        ):
            check_dialog(candidate, f"{label}, {'UDP' if udp else 'TCP'}", [
                ("DESCRIBE", base, None, 401), describe, video, mic,
                ("PLAY", base, digest(base, method="PLAY"), 200),
                ("TEARDOWN", base, digest(base, method="TEARDOWN"), 200),
            ], udp=udp, options=("--mic",))

    describe = ("DESCRIBE", URL, digest(URL), 200)
    track = URL + "/track2"
    auth = digest(URL, method="SETUP")
    check_dialog(candidate, "Absolute aggregate requires DESCRIBE on this connection",
                 [("SETUP", track, auth, 401)], options=("--mic",))
    check_dialog(candidate, "Absolute aggregate requires advertised audio",
                 [describe, ("SETUP", track, auth, 401)], options=("--enable-mic-after-describe",))
    for invalid_target in (URL + "/track3", track + "?x=1", track.replace("192.0.2.10", "other"),
                           track.replace(PATH, ":554" + PATH)):
        check_dialog(candidate, "Absolute aggregate rejects " + invalid_target,
                     [describe, ("SETUP", invalid_target, auth, 401)], options=("--audio",))
    for invalid_uri in (URL.replace("192.0.2.10", "other"), URL.replace(PATH, ":554" + PATH),
                        URL + "/", URL + "?x=1", URL.replace("://", "://user@")):
        check_dialog(candidate, "Absolute aggregate rejects signed URI " + invalid_uri,
                     [describe, ("SETUP", track, digest(invalid_uri, method="SETUP"), 401)], options=("--mic",))
    for field, wrong in (("nonce", "stale"), ("password", "wrong"), ("realm", "wrong"), ("method", "PLAY"),
                         ("signed_uri", PATH)):
        auth_options = {"method": "SETUP", field: wrong}
        check_dialog(candidate, "Absolute aggregate rejects wrong " + field,
                     [describe, ("SETUP", track, digest(URL, **auth_options), 401)], options=("--mic",))
    with subprocess.Popen([candidate, "--audio"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as handler:
        try:
            exchange(handler, 1, "DESCRIBE", URL, digest(URL), 200,
                     ["Require: www.onvif.org/ver20/backchannel"])
            transport = ["Transport: RTP/AVP/TCP;unicast;interleaved=0-1"]
            exchange(handler, 2, "SETUP", URL + "/track3", auth, 401, transport)
            fields, _ = exchange(handler, 3, "SETUP", URL + "/track1", auth, 200, transport)
            exchange(handler, 4, "SETUP", track, auth, 454,
                     ["Transport: RTP/AVP/TCP;unicast;interleaved=2-3", "Session: incorrect"])
            exchange(handler, 5, "PLAY", track, digest(URL, method="PLAY"), 401,
                     ["Session: " + fields["session"]])
        finally:
            handler.stdin.close()
    assert handler.returncode == 0
    with subprocess.Popen([candidate, "--audio"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as handler:
        try:
            exchange(handler, 1, "DESCRIBE", URL, digest(PATH), 200,
                     ["Require: www.onvif.org/ver20/backchannel"])
            speaker = URL + "/track3"
            exchange(handler, 2, "SETUP", speaker, digest(PATH, method="SETUP"), 401, transport)
            exchange(handler, 3, "SETUP", speaker, digest(speaker, method="SETUP"), 200, transport)
        finally:
            handler.stdin.close()
    assert handler.returncode == 0
    print("Absolute aggregate still requires the correct RTSP session and is scoped to receive-track SETUP")


def main():
    with tempfile.TemporaryDirectory(prefix="nest-rtsp-test-") as tmp:
        tmp = Path(tmp)
        harness = tmp / "harness.c"
        harness.write_text(HARNESS)
        after = tmp / "handler"
        compile_handler(ROOT / "nest_rtsp/nest_rtsp.c", harness, after)
        live555_regressions(after)
        advertised_controls(after, 200, audio=True)
        advertised_controls(after, 200, userinfo=True)
        check(after, "HiLook DESCRIBE", URL, digest(PATH), 200)
        check(after, "HiLook DESCRIBE with qop=auth", URL, digest(PATH, qop="auth"), 200)
        check(after, "Absolute Digest URI", URL, digest(URL), 200)
        check(after, "Both URIs relative", PATH, digest(PATH), 200)
        check(after, "IPv6 authority and port", "RTSP://[fd00::1]:554/stream1", digest(PATH), 200)
        check(after, "Track SETUP", URL + "/track1", digest(PATH + "/track1", method="SETUP"), 200,
              method="SETUP", headers="Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n")
        check(after, "Exact query", URL + "?quality=1", digest(PATH + "?quality=1"), 200)
        check(after, "Wrong password", URL, digest(PATH, password="wrong"), 401)
        check(after, "Wrong username", URL, digest(PATH, user="viewer"), 401)
        check(after, "Wrong realm", URL, digest(PATH, realm="other"), 401)
        check(after, "Wrong nonce", URL, digest(PATH, nonce="stale"), 401)
        check(after, "Wrong signed URI", URL, digest(PATH, signed_uri=URL), 401)
        check(after, "Unsupported qop", URL, digest(PATH, qop="auth-int"), 401)
        check(after, "Wrong path", URL, digest("/stream2"), 401)
        check(after, "Suffix mismatch", URL, digest(PATH + "/"), 401)
        check(after, "Wrong absolute authority", URL, digest("rtsp://other/stream1"), 401)
        check(after, "Missing query", URL + "?quality=1", digest(PATH), 401)
        check(after, "Slash inside authority query", "rtsp://camera?next=/stream1", digest(PATH), 401)
        check(after, "Empty authority", "rtsp:///stream1", digest(PATH), 401)
        check(after, "Basic good password", URL, basic(PASSWORD), 200)
        check(after, "Basic bad password", URL, basic("wrong"), 401)
        check(after, "Missing authorization", URL, None, 401)

        long_uri = "/" + "p" * 254
        check(after, "Exact long path", "rtsp://camera" + long_uri, digest(long_uri), 200)
        check(after, "Extra bytes in Digest URI", "rtsp://camera" + long_uri,
              digest(long_uri + "x", signed_uri=long_uri), 401)
        long_url = "rtsp://" + "a" * (511 - 7 - len(long_uri)) + long_uri
        check(after, "Maximum request URI length", long_url, digest(long_uri), 200)
        check(after, "Oversized request URI", long_url + "x", digest(long_uri), 400)
        long_auth = digest(PATH) + ", padding=" + "a" * 1024
        check(after, "Oversized Digest header", URL, long_auth, 401)


if __name__ == "__main__":
    main()
