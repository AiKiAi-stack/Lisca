import json
from pathlib import Path
import time

import pytest

import run_real_browser_acceptance as acceptance


def test_recording_preserves_sentence_commit_context_for_independent_replay(tmp_path):
    media = tmp_path / "sample.mp4"
    media.write_bytes(b"fixed candidate input")
    output = tmp_path / "recording.json"
    event = {"type": "preview", "sentence_id": 1, "beg": 0, "end": 2,
             "text": "未来发", "source_text": "未来发展趋势", "source_start": 0,
             "source_end": 3, "commit_reason": "timeout", "commit_id": 1,
             "revision": 2, "is_final": False, "words": [[0, 1, "未来"], [1, 2, "发"]]}
    acceptance.write_browser_recording(
        media_path=str(media), output_path=output, events=[event], status="cancelled",
        completion_signal="cancelled", completion_reason="cancelled", errors=[],
        started_at="2026-11-14T00:00:00+00:00", started=time.monotonic(), metadata={},
    )
    saved = json.loads(output.read_text())["events"][0]
    for field in ("source_text", "source_start", "source_end", "commit_reason",
                  "commit_id", "revision", "is_final", "words"):
        assert saved[field] == event[field]


def test_recording_preserves_the_live_preparation_requirement(tmp_path):
    media = tmp_path / "sample.mp4"
    media.write_bytes(b"fixed candidate input")
    output = tmp_path / "recording.json"
    acceptance.write_browser_recording(
        media_path=str(media), output_path=output,
        events=[{"type": "ready", "original": True, "buffered": True,
                 "start_at": 0, "prepare_ahead_sec": 10}], status="cancelled",
        completion_signal="cancelled", completion_reason="cancelled", errors=[],
        started_at="2026-11-15T00:00:00+00:00", started=time.monotonic(), metadata={},
    )
    saved = json.loads(output.read_text())["events"][0]
    assert saved["prepare_ahead_sec"] == 10


def test_recording_preserves_caption_recovery_status(tmp_path):
    media = tmp_path / "sample.mp4"
    media.write_bytes(b"fixed candidate input")
    output = tmp_path / "recording.json"
    acceptance.write_browser_recording(
        media_path=str(media), output_path=output,
        events=[{"type": "status", "caption_state": "ready", "sentence_id": 14,
                 "message": "字幕已就绪，继续播放"}],
        status="cancelled", completion_signal="cancelled",
        completion_reason="cancelled", errors=[],
        started_at="2026-11-24T00:00:00+00:00", started=time.monotonic(), metadata={},
    )
    saved = json.loads(output.read_text())["events"][0]
    assert saved == {"type": "status", "caption_state": "ready",
                     "sentence_id": 14, "message": "字幕已就绪，继续播放",
                     "observed_after_ms": saved["observed_after_ms"]}


def test_capped_recording_keeps_cancelled_truth_and_redacts_transport_secrets(tmp_path):
    media = tmp_path / "sample.mp4"
    media.write_bytes(b"fixed local test input")
    output = tmp_path / "recording.json"
    source_before = {"identity": acceptance.file_identity(media),
                     "sha256": acceptance.sha256_file(media)}
    secret = "bearer-value-that-must-not-escape"
    events = [
        acceptance.sanitize_ws_event({
            "type": "subtitle", "beg": 0, "end": 1, "text": "Keep these words",
            "is_final": True, "sentence_id": "1", "authorization": f"Bearer {secret}",
            "session_url": f"wss://media.example/ws?session={secret}",
        }, 25),
    ]

    recording = acceptance.write_browser_recording(
        media_path=str(media), output_path=output, events=events, status="cancelled",
        completion_signal="cancelled", completion_reason="cancelled", errors=[],
        started_at="2026-10-25T00:00:00+00:00", started=time.monotonic() - 5,
        metadata={"session_post_start_count": 1}, source_before=source_before,
    )

    saved = json.loads(output.read_text(encoding="utf-8"))
    assert recording["recording_status"] == saved["recording_status"] == "cancelled"
    assert recording["completion_reason"] == "cancelled"
    assert not any(event["type"] == "end" for event in saved["events"])
    assert recording["simulated_recognition"] is False
    assert recording["real_accuracy_tested"] is False
    assert recording["acoustic_sync_assessed"] is False
    assert recording["user_audio_heard"] is False
    assert recording["input_unchanged"] is True
    assert saved["final_cues"][0]["text"] == "Keep these words"
    assert "source_verified" not in saved
    artifact_text = output.read_text(encoding="utf-8")
    assert secret not in artifact_text
    assert "Bearer " not in artifact_text
    assert "session_url" not in artifact_text


def test_optional_share_http_failure_is_diagnostic_but_session_start_is_fatal():
    share_diagnostic, share_failure = acceptance.classify_http_response(
        "POST", "/share/start", 500)
    session_diagnostic, session_failure = acceptance.classify_http_response(
        "POST", "/api/cloud/sessions", 500)
    stop_path = "/api/cloud/sessions/private-capability"
    stop_diagnostic, stop_failure = acceptance.classify_http_response(
        "DELETE", stop_path, 500)

    assert share_diagnostic == {
        "type": "http_response_error", "endpoint_category": "share_start", "status": 500}
    assert share_failure is None
    assert session_diagnostic == {
        "type": "http_response_error", "endpoint_category": "session_start", "status": 500}
    assert session_failure == {"type": "session_start_http_error", "status": 500}
    assert stop_diagnostic == {
        "type": "http_response_error", "endpoint_category": "session_stop", "status": 500}
    assert stop_failure is None
    assert "private-capability" not in str((session_diagnostic, session_failure,
                                            stop_diagnostic, stop_failure))


def test_player_failure_classification_is_separate_from_console_diagnostics():
    console_kind, console = acceptance.classify_runtime_error(
        "console", "Failed to load resource: HTTP 500 https://host.invalid/private?token=secret")
    page_kind, _page_error = acceptance.classify_runtime_error("page", "uncaught callback")
    websocket_kind, websocket_error = acceptance.classify_runtime_error("websocket")

    assert console_kind == "diagnostic"
    assert console["type"] == "console_error"
    assert "secret" not in console["message"]
    assert page_kind == "failure"
    assert websocket_kind == "failure"
    assert websocket_error == {"type": "websocket_transport_error"}
    assert acceptance.fatal_player_sample({"status_is_error": False,
                                            "media_error_code": 0}) is None
    assert acceptance.fatal_player_sample({"status_is_error": True,
                                            "media_error_code": 0}) == {"type": "ui_fatal"}
    assert acceptance.fatal_player_sample({"status_is_error": False,
                                            "media_error_code": 4}) == {
        "type": "media_error", "code": 4}


def test_browser_launch_failure_cannot_report_valid_sampling(tmp_path, monkeypatch):
    media = tmp_path / "sample.wav"
    media.write_bytes(b"source identity only; browser launch must fail first")

    def fail_launch(_playwright):
        raise RuntimeError("browser dependency unavailable")

    monkeypatch.setattr(acceptance, "launch_browser", fail_launch)
    args = acceptance.parse_args(["--media", str(media), "--label", "no-browser",
                                  "--output", str(tmp_path)])
    result = acceptance.collect(args)
    report = json.loads((tmp_path / "no-browser.report.json").read_text())

    assert result["session_post_start_count"] == 0
    assert result["exit_ok"] is False
    assert report["sampling"]["sample_count"] == 0
    assert result["measurement_status"] == "measurement_invalid"
    assert report["sampling"]["status"] == "measurement_invalid"
    assert set(report["metrics"]) == {
        "media_eof", "cache_jump", "session_count", "cancellation",
        "continuity", "readability", "sync", "coverage", "resources",
    }
    assert {metric["status"] for metric in report["metrics"].values()} == {"unknown"}
    assert all(metric["reason"] for metric in report["metrics"].values())


def test_direct_eof_checkpoints_and_session_count_survive_a_109ms_sampling_gap(
        tmp_path, monkeypatch):
    media = tmp_path / "sample.wav"
    media.write_bytes(b"fixed local input")

    def on_start(page):
        socket = page.open_session()
        page.schedule(1.5, lambda: socket.send({"type": "end", "reason": "completed"}))
        page.schedule(1.6, lambda: setattr(page, "ended", True))

    result, report, _recording, _page, _clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label="sampling-gap", seconds=1, on_start=on_start,
        observe_recovery=False, media=str(media), checkpoints=[5.1, 600],
        sample_gap_at_ms=1000)

    assert report["sampling"]["status"] == "measurement_invalid"
    assert report["sampling"]["max_observed_gap_ms"] == pytest.approx(109, abs=0.1)
    assert result["exit_ok"] is False
    metrics = report["metrics"]
    for name in ("media_eof", "cache_jump", "session_count"):
        assert metrics[name]["status"] == "observed", name
        assert metrics[name]["reason"], name
    jump = metrics["cache_jump"]["evidence"]["checkpoints"]
    assert [item["target_seconds"] for item in jump] == [5.1, 600.0]
    assert all(item["media_time"] == item["target_seconds"] for item in jump)
    assert all(item["screenshot_written"] is True for item in jump)
    assert all(item["session_post_delta"] == 0 for item in jump)
    assert metrics["session_count"]["evidence"]["count"] == 1
    for name in ("cancellation", "continuity", "readability", "sync", "coverage",
                 "resources"):
        assert metrics[name]["status"] == "unknown", name
        assert metrics[name]["reason"], name


@pytest.mark.parametrize(("mutation", "expected"), [
    ("replace", "failed"),
    ("delete", "unknown"),
])
def test_local_input_identity_mismatch_blocks_source_bound_metrics(
        tmp_path, monkeypatch, mutation, expected):
    media = tmp_path / "sample.wav"
    media.write_bytes(b"fixed local input")

    def change_input():
        if mutation == "replace":
            media.write_bytes(b"replacement input with a different identity")
        else:
            media.unlink()

    def on_start(page):
        socket = page.open_session()
        page.schedule(1.3, change_input)
        page.schedule(1.5, lambda: socket.send({"type": "end", "reason": "completed"}))
        page.schedule(1.6, lambda: setattr(page, "ended", True))

    _result, report, recording, _page, _clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label=f"input-{mutation}", seconds=1, on_start=on_start,
        observe_recovery=False, media=str(media), checkpoints=[5.1])

    assert recording["input_unchanged"] is False
    metrics = report["metrics"]
    for name in ("media_eof", "cache_jump", "continuity"):
        assert metrics[name]["status"] == expected, name
        assert "input" in metrics[name]["reason"], name
    assert metrics["session_count"]["status"] == "observed"
    assert metrics["session_count"]["evidence"]["count"] == 1


@pytest.mark.parametrize(("offset", "starts_session", "screenshot_failure", "expected"), [
    (0.25, False, False, "failed"),
    (0.0, True, False, "failed"),
    (0.0, False, True, "unknown"),
])
def test_cache_jump_metric_requires_tolerance_screenshot_and_no_new_session(
        tmp_path, monkeypatch, offset, starts_session, screenshot_failure, expected):
    media = tmp_path / "sample.wav"
    media.write_bytes(b"fixed local input")

    def on_start(page):
        socket = page.open_session()
        page.schedule(1.5, lambda: socket.send({"type": "end", "reason": "completed"}))
        page.schedule(1.6, lambda: setattr(page, "ended", True))

    result, report, _recording, _page, _clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label="checkpoint-evidence", seconds=1, on_start=on_start,
        observe_recovery=False, media=str(media), checkpoints=[5.1],
        checkpoint_time_offset=offset,
        checkpoint_starts_session=starts_session,
        checkpoint_screenshot_failure=screenshot_failure)

    assert result["exit_ok"] is False
    assert report["metrics"]["cache_jump"]["status"] == expected
    assert report["metrics"]["cache_jump"]["reason"]


def test_clean_valid_sampling_keeps_direct_metrics_observed_and_unproven_metrics_unknown(
        tmp_path, monkeypatch):
    media = tmp_path / "sample.wav"
    media.write_bytes(b"fixed local input")

    def on_start(page):
        page.ended = True
        page.open_session().send({"type": "end", "reason": "completed"})

    result, report, _recording, _page, _clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label="clean-sampling", seconds=1, on_start=on_start,
        observe_recovery=False, media=str(media))

    assert report["sampling"]["status"] == "valid"
    assert result["exit_ok"] is True
    assert report["metrics"]["media_eof"]["status"] == "observed"
    assert report["metrics"]["session_count"]["status"] == "observed"
    assert report["metrics"]["continuity"]["status"] == "observed"
    for name in ("cache_jump", "readability", "sync", "coverage", "resources"):
        assert report["metrics"][name]["status"] == "unknown", name
    assert report["metrics"]["sync"]["evidence"]["scorer"] == (
        "tests/acceptance/score_acoustic_acceptance.py")


def test_post_after_the_last_checkpoint_fails_the_cache_jump_metric():
    metrics = acceptance.build_metric_evidence(
        browser_observed=True,
        sampling_valid=True,
        remote=False,
        samples=[{"observed_after_ms": 0, "ended": True,
                  "media_time": 1802.0, "duration": 1802.0}],
        checkpoints=[{
            "target_seconds": 5.1,
            "media_time": 5.1,
            "sampling_tolerance_seconds": 0.1,
            "within_sampling_tolerance": True,
            "screenshot_written": True,
            "session_post_delta": 0,
        }],
        checkpoints_requested=True,
        session_post_start_count=2,
        operator_stop={},
        acoustic_sync_assessed=False,
        checkpoint_post_delta=1,
    )

    assert metrics["cache_jump"]["status"] == "failed"
    assert "after" in metrics["cache_jump"]["reason"]


def test_acoustic_capture_requires_a_local_reference_bound_input(tmp_path):
    reference = tmp_path / "reference.json"
    media = tmp_path / "sample.wav"
    reference.write_text("{}", encoding="utf-8")
    media.write_bytes(b"input identity only")

    with pytest.raises(SystemExit):
        acceptance.parse_args(["--media", str(media), "--label", "missing-ref",
                               "--capture-acoustic-sync"])
    with pytest.raises(SystemExit):
        acceptance.parse_args(["--media", "https://media.test/live.m3u8",
                               "--label", "remote-capture", "--reference", str(reference),
                               "--language", "en", "--capture-acoustic-sync"])

    args = acceptance.parse_args(["--media", str(media), "--label", "local-capture",
                                  "--reference", str(reference), "--language", "en",
                                  "--capture-acoustic-sync"])

    assert args.capture_acoustic_sync is True


def test_playback_evidence_cli_accepts_only_unscored_local_or_hls_inputs(tmp_path):
    local = tmp_path / "long.wav"
    local.write_bytes(b"synthetic parser-only input")
    local_args = acceptance.parse_args([
        "--media", str(local), "--label", "long-local", "--capture-playback-evidence",
    ])
    hls_args = acceptance.parse_args([
        "--media", "https://media.test/live.m3u8?token=fixture", "--label", "long-hls",
        "--capture-playback-evidence",
    ])

    assert local_args.capture_playback_evidence is True
    assert hls_args.capture_playback_evidence is True
    for media in ("https://media.test/video.mp4", "https://youtube.test/watch?v=1",
                  "rtsp://media.test/live.m3u8"):
        with pytest.raises(SystemExit):
            acceptance.parse_args([
                "--media", media, "--label", "unsupported", "--capture-playback-evidence",
            ])
    with pytest.raises(SystemExit):
        acceptance.parse_args([
            "--media", str(local), "--label", "scored", "--reference", "reference.json",
            "--language", "en", "--capture-playback-evidence",
        ])
    with pytest.raises(SystemExit):
        acceptance.parse_args([
            "--media", str(local), "--label", "both", "--capture-playback-evidence",
            "--capture-acoustic-sync",
        ])


@pytest.mark.parametrize("media", [r"C:\media\long.mp4", "C:/media/long.mp4"])
def test_playback_evidence_cli_treats_absolute_windows_paths_as_local(media):
    args = acceptance.parse_args([
        "--media", media, "--label", "windows-local", "--capture-playback-evidence",
    ])

    assert args.capture_playback_evidence is True
    assert not args.media.startswith(("http://", "https://"))


def test_readability_video_cli_is_opt_in_without_audio_or_clock_modes(tmp_path):
    media = tmp_path / "film.wav"
    media.write_bytes(b"synthetic parser-only input")

    default = acceptance.parse_args(["--media", str(media), "--label", "no-video"])
    enabled = acceptance.parse_args([
        "--media", str(media), "--label", "video", "--capture-readability-video",
    ])

    assert default.capture_readability_video is False
    assert enabled.capture_readability_video is True
    assert enabled.capture_acoustic_sync is False
    assert enabled.capture_playback_evidence is False


def test_error_message_presence_survives_recording_sanitization_without_raw_text(tmp_path):
    event = acceptance.sanitize_ws_event({"type": "error",
        "message": "private provider details must not be saved"}, 30)
    recording = acceptance.write_browser_recording(
        media_path="https://media.test/live.m3u8", output_path=tmp_path / "error.json",
        events=[event], status="failed", completion_signal=None,
        completion_reason="completion_unverified", errors=[],
        started_at="2026-10-25T00:00:00+00:00", started=time.monotonic(), metadata={})

    assert recording["events"][0]["message_present"] is True
    assert "private provider details" not in (tmp_path / "error.json").read_text()


def _run_collect_with_fake_browser(monkeypatch, tmp_path, *, label, seconds, on_start,
                                   observe_recovery=True, media=None,
                                   playback_evidence=False, readability_video=False,
                                   video_failure=None, candidate_identity=None,
                                   max_session_posts=None,
                                   browser_clock_samples=None,
                                   monotonic_ns_samples=None, captured_audio=None, installation=None, pixel_failure=False, runtime_audio_failure=False, runtime_clock_failure=False,
                                   acoustic_sync=False, save_failure=False, status_sequence=None,
                                   stop_file=None, observe_completed_playback=False,
                                   checkpoints=None, checkpoint_time_offset=0.0,
                                   checkpoint_starts_session=False,
                                   checkpoint_screenshot_failure=False,
                                   sample_gap_at_ms=None):
    clock = {"now": 100.0}

    class Request:
        def __init__(self, method, url):
            self.method = method
            self.url = url

    class Response:
        def __init__(self, request, status):
            self.request = request
            self.url = request.url
            self.status = status

    class Route:
        def __init__(self, request):
            self.request = request
            self.continued = False
            self.aborted = False

        def continue_(self):
            self.continued = True

        def abort(self):
            self.aborted = True

    class Socket:
        def __init__(self, url="ws://127.0.0.1:8002/ws?session=TEST_ONLY_SOCKET_CAPABILITY"):
            self.url = url
            self.listeners = {}

        def on(self, name, callback):
            self.listeners[name] = callback

        def send(self, event):
            self.listeners["framereceived"](json.dumps(event))

    class Locator:
        def __init__(self, page, selector):
            self.page = page
            self.selector = selector

        def fill(self, _value):
            pass

        def click(self):
            if self.selector == "#start":
                self.page.start()
            elif self.selector == "#stop":
                self.page.stop()

        def is_visible(self):
            return self.selector == "#stop" and self.page.active

        def evaluate(self, script, arg=None):
            assert self.selector == "#player"
            if "duration" in script:
                return self.page.duration
            assert "currentTime" in script
            self.page.current_time = float(arg)
            if checkpoint_starts_session:
                self.page._request("POST")
            return None

    class Context:
        def __init__(self, page):
            self.page = page

        def close(self):
            self.page.capture_order.append("context_close")

    class Video:
        def __init__(self, page):
            self.page = page

        def save_as(self, path):
            self.page.capture_order.append("video_save")
            if video_failure == "save_error":
                raise RuntimeError("video save failed")
            if video_failure != "missing_file":
                Path(path).write_bytes(b"webm video")

    class Page:
        def __init__(self):
            self.handlers = {}
            self.routes = []
            self.scheduled = []
            self.sample_buffer = []
            self.next_sample_at = None
            self.sampler_started_at = None
            self.active = False
            self.start_clicks = 0
            self.save_calls = 0
            self.status = "正在识别音频…"
            self.status_is_error = False
            self.retry_visible = False
            self.caption = ""
            self.ended = False
            self.duration = 1802.0
            self.current_time = 0.0
            self.new_page_options = {}
            self.capture_order = []
            self.request_routes = []
            self.context = Context(self)
            self.video = None if video_failure == "no_object" else Video(self)

        def on(self, name, callback):
            self.handlers.setdefault(name, []).append(callback)

        def route(self, _pattern, callback):
            self.routes.append(callback)

        def set_default_timeout(self, _milliseconds):
            pass

        def goto(self, *_args, **_kwargs):
            pass

        def locator(self, selector):
            return Locator(self, selector)

        def evaluate(self, script, *_args):
            if script == acceptance.SAMPLER_START:
                self.sampler_started_at = clock["now"]
                self.next_sample_at = clock["now"]
                self._sample()
                return None
            if "__acousticCapture?.status()" in script:
                if status_sequence is not None:
                    return status_sequence.pop(0) if status_sequence else "recorder_error"
                return (("recorder_error" if runtime_audio_failure else "clock_error")
                        if (runtime_audio_failure or runtime_clock_failure) and self.active else "recording")
            if "performance.now()" in script and "__realAcceptanceSampler" in script:
                return browser_clock_samples.pop(0) if browser_clock_samples else None
            if "__realAcceptanceSampler?.drain()" in script:
                batch, self.sample_buffer = self.sample_buffer, []
                return batch
            if "__realAcceptanceSampler?.stop()" in script:
                self._sample()
                return None
            if script == "() => new Promise(requestAnimationFrame)":
                return None
            raise AssertionError(f"Unexpected collector page evaluation: {script}")

        def wait_for_function(self, *_args, **_kwargs):
            pass

        def screenshot(self, path=None, **_kwargs):
            if checkpoint_screenshot_failure:
                raise RuntimeError("screenshot unavailable")
            Path(path).write_bytes(b"png")
            return b"png"

        def _sample(self, observed_at=None):
            observed_at = clock["now"] if observed_at is None else observed_at
            elapsed = max(0.0, observed_at - self.sampler_started_at)
            self.sample_buffer.append({
                "observed_after_ms": round(elapsed * 1000),
                "media_time": elapsed,
                "duration": self.duration,
                "ended": self.ended,
                "paused": False,
                "seeking": False,
                "ready_state": 4,
                "network_state": 1,
                "media_error_code": 0,
                "buffering": False,
                "buffered_ahead_seconds": 1.0,
                "visible_text": self.caption,
                "visible": bool(self.caption),
                "status": self.status,
                "status_is_error": self.status_is_error,
                "retry_visible": self.retry_visible,
                "stop_visible": self.active,
                "line_count": 1 if self.caption else 0,
                "clipped": False,
                "height_clipped": False,
            })

        def _request(self, method, *, path=None, status=200):
            path = path or ("/api/cloud/sessions" if method == "POST" else
                            "/api/cloud/sessions/TEST_ONLY_SESSION_CAPABILITY")
            request = Request(method, acceptance.BASE + path)
            route = Route(request)
            if method == "POST":
                self.request_routes.append(route)
                for callback in self.routes:
                    callback(route)
            if status is not None and not route.aborted:
                for callback in self.handlers.get("response", []):
                    callback(Response(request, status))

        def open_session(self, *, response_status=200):
            self._request("POST", status=response_status)
            return self.open_socket()

        def open_socket(self, url="ws://127.0.0.1:8002/ws?session=TEST_ONLY_SOCKET_CAPABILITY"):
            socket = Socket(url)
            for callback in self.handlers.get("websocket", []):
                callback(socket)
            return socket

        def start(self):
            self.start_clicks += 1
            self.active = True
            on_start(self)

        def stop(self):
            self.active = False
            self._request("DELETE")

        def schedule(self, after_seconds, callback):
            self.scheduled.append((clock["now"] + after_seconds, callback))
            self.scheduled.sort(key=lambda event: event[0])

        def wait_for_timeout(self, milliseconds):
            target = clock["now"] + milliseconds / 1000
            while self.scheduled and self.scheduled[0][0] <= target:
                at, callback = self.scheduled.pop(0)
                clock["now"] = at
                callback()
            clock["now"] = target
            while self.next_sample_at is not None and self.next_sample_at <= target:
                self._sample(self.next_sample_at)
                step = 0.05
                if (sample_gap_at_ms is not None
                        and abs((self.next_sample_at - self.sampler_started_at) * 1000
                                - sample_gap_at_ms) < 0.5):
                    step = 0.109
                self.next_sample_at += step

    page = Page()

    class Browser:
        def new_page(self, **kwargs):
            page.new_page_options = kwargs
            return page

        def close(self):
            pass

    class Playwright:
        def __enter__(self):
            return object()

        def __exit__(self, *_args):
            pass

    monkeypatch.setattr(acceptance.time, "monotonic", lambda: clock["now"])
    if monotonic_ns_samples is not None:
        ns_values = iter(monotonic_ns_samples)
        monkeypatch.setattr(acceptance.time, "monotonic_ns", lambda: next(ns_values))
    monkeypatch.setattr(acceptance, "sync_playwright", Playwright)
    monkeypatch.setattr(acceptance, "launch_browser", lambda _playwright: Browser())
    if candidate_identity is not None:
        monkeypatch.setattr(acceptance, "_candidate_identity", lambda: candidate_identity)

    def stop_if_active(active_page):
        if active_page.locator("#stop").is_visible():
            active_page.locator("#stop").click()

    monkeypatch.setattr(acceptance, "stop_if_active", stop_if_active)
    def fake_install_audio_capture(target_page, media_element_id="audioEl"):
        target_page.capture_target = media_element_id
        return {"status": "installed", "media_element_id": media_element_id,
                "media_element_muted": False, "media_element_volume": 1.0,
                "output_clock_supported": True, **(installation or {})}

    monkeypatch.setattr(acceptance, "install_audio_capture", fake_install_audio_capture)
    def fake_save_audio_capture(target_page, *_args):
        target_page.save_calls += 1
        if save_failure:
            raise RuntimeError("download failed")
        return {"status": "captured", "media_element_id": target_page.capture_target,
                "signal_observed": True, "media_element_muted": False, "media_element_volume": 1.0,
                **(captured_audio or {})}

    monkeypatch.setattr(acceptance, "save_audio_capture", fake_save_audio_capture)

    def fake_snapshot(target_page):
        return {"time": target_page.current_time + checkpoint_time_offset,
                "paused": True, "text": "captioned checkpoint frame",
                "status": "", "lines": 1, "clipped": False}

    monkeypatch.setattr(acceptance, "snapshot", fake_snapshot)
    if pixel_failure:
        def fail_screenshot(*_args):
            raise RuntimeError("capture failed")
        monkeypatch.setattr(acceptance, "capture_visible_screenshot", fail_screenshot)
    if acoustic_sync:
        media_file = tmp_path / f"{label}.wav"
        media_file.write_bytes(b"synthetic fixture")
        media = str(media_file)
        observe_recovery = False
    argv = ["--media", media or "https://media.test/live.m3u8?token=TEST_ONLY_MEDIA_CAPABILITY",
            "--label", label, "--output", str(tmp_path), "--seconds", str(seconds)]
    if observe_recovery:
        argv.append("--observe-recovery")
    if observe_completed_playback:
        argv.append("--observe-completed-playback")
    if playback_evidence:
        argv.append("--capture-playback-evidence")
    if readability_video:
        argv.append("--capture-readability-video")
    if acoustic_sync:
        argv.extend(["--capture-acoustic-sync", "--reference", str(tmp_path / "ref.json"),
                     "--language", "en"])
    if stop_file is not None:
        argv.extend(["--stop-file", str(stop_file)])
    if checkpoints is not None:
        argv.extend(["--checkpoints", ",".join(str(point) for point in checkpoints)])
    if max_session_posts is not None:
        argv.extend(["--max-session-posts", str(max_session_posts)])
    args = acceptance.parse_args(argv)
    result = acceptance.collect(args)
    report = json.loads((tmp_path / f"{label}.report.json").read_text(encoding="utf-8"))
    recording = json.loads((tmp_path / f"{label}.recording.json").read_text(encoding="utf-8"))
    return result, report, recording, page, clock


def _end_local_playback(page):
    page.ended = True
    page.open_session().send({"type": "end", "reason": "completed"})


def test_readability_video_records_viewport_and_saves_after_context_close(tmp_path, monkeypatch):
    media = tmp_path / "film.wav"
    media.write_bytes(b"synthetic local identity")

    result, report, recording, page, _clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label="readability", seconds=1,
        on_start=_end_local_playback, observe_recovery=False, media=str(media),
        readability_video=True, candidate_identity=("candidate-sha", True))

    assert result["exit_ok"] is True
    assert page.new_page_options["viewport"] == {"width": 1280, "height": 800}
    assert page.new_page_options["record_video_size"] == {"width": 1280, "height": 800}
    assert page.new_page_options["record_video_dir"] == str(
        tmp_path / "readability.readability-frames")
    assert page.capture_order == ["context_close", "video_save"]
    saved = tmp_path / "readability.readability.webm"
    video = report["readability_video"]
    assert video["status"] == "captured"
    assert video["path"] == str(saved)
    assert video["size_bytes"] == len(b"webm video")
    assert video["sha256"] == acceptance.sha256_file(saved)
    assert video["viewport"] == {"width": 1280, "height": 800}
    assert video["playwright_default_fps"] == 25
    assert video["actual_fps_verified"] is False
    assert video["candidate_revision"] == "candidate-sha"
    assert video["candidate_worktree_dirty"] is True
    relation = video["clock_relation"]
    assert relation["status"] == "unknown"
    assert relation["video_pts_zero_confirmed"] is False
    assert (relation["dom_sampler_start_after_context_creation_ms"]["min"]
            <= relation["dom_sampler_start_after_context_creation_ms"]["max"])
    assert video["input"] == {
        "source_kind": "local_file", "value": str(media.resolve()),
        "sha256": acceptance.sha256_file(media),
        "identity_before": recording["input_identity_before"],
        "identity_after": recording["input_identity_after"], "unchanged": True}
    assert "playback_evidence" not in report
    assert "acoustic_capture" not in report


def test_readability_video_refuses_existing_target_before_browser_start(tmp_path, monkeypatch):
    media = tmp_path / "film.wav"
    media.write_bytes(b"synthetic local identity")
    target = tmp_path / "readability.readability.webm"
    target.write_bytes(b"original readability evidence")

    result, report, recording, page, _clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label="readability", seconds=1,
        on_start=_end_local_playback, observe_recovery=False, media=str(media),
        readability_video=True)

    assert target.read_bytes() == b"original readability evidence"
    assert page.start_clicks == 0
    assert page.new_page_options == {}
    assert report["session_post_start_count"] == 0
    assert report["readability_video"]["status"] == "failed"
    assert "already exists" in report["readability_video"]["reason"]
    assert any(error["type"] == "readability_video_target_exists"
               for error in recording["errors"])
    assert result["exit_ok"] is False


def test_default_collection_does_not_enable_readability_video(tmp_path, monkeypatch):
    media = tmp_path / "film.wav"
    media.write_bytes(b"synthetic local identity")

    result, report, _recording, page, _clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label="no-video", seconds=1,
        on_start=_end_local_playback, observe_recovery=False, media=str(media))

    assert result["exit_ok"] is True
    assert "record_video_dir" not in page.new_page_options
    assert "readability_video" not in report


@pytest.mark.parametrize("video_failure", ["save_error", "missing_file", "no_object"])
def test_readability_video_capture_failure_cannot_report_success(
        tmp_path, monkeypatch, video_failure):
    media = tmp_path / "film.wav"
    media.write_bytes(b"synthetic local identity")

    result, report, recording, page, _clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label="video-failed", seconds=1,
        on_start=_end_local_playback, observe_recovery=False, media=str(media),
        readability_video=True, video_failure=video_failure)

    assert result["exit_ok"] is False
    assert result["recording_status"] == "failed"
    assert report["readability_video"]["status"] == "failed"
    assert any(error["type"] == "readability_video_unavailable"
               for error in report["errors"])
    assert "readability_video_unavailable" in {error["type"]
                                               for error in recording["errors"]}
    assert page.capture_order == ([] if video_failure == "no_object" else
                                  ["context_close", "video_save"])


def test_max_session_posts_allows_first_post_and_refuses_second_before_forwarding(
        tmp_path, monkeypatch):
    def on_start(page):
        page._request("POST")
        page._request("POST")

    result, report, _recording, page, _clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label="post-limit", seconds=5, on_start=on_start,
        observe_recovery=False, max_session_posts=1)

    first, second = page.request_routes
    assert (first.continued, first.aborted) == (True, False)
    assert (second.continued, second.aborted) == (False, True)
    assert report["session_post_start_count"] == 1
    assert report["session_post_rejected_count"] == 1
    assert report["max_session_posts"] == 1
    assert any(error["type"] == "session_post_limit_exceeded"
               for error in report["errors"])
    assert result["recording_status"] == "failed"
    assert result["exit_ok"] is False


def test_max_session_posts_cli_requires_a_positive_integer(tmp_path):
    media = tmp_path / "film.wav"
    media.write_bytes(b"synthetic parser-only input")

    limited = acceptance.parse_args([
        "--media", str(media), "--label", "limited", "--max-session-posts", "1",
    ])
    default = acceptance.parse_args(["--media", str(media), "--label", "default"])

    assert limited.max_session_posts == 1
    assert default.max_session_posts is None
    for value in ("0", "-3"):
        with pytest.raises(SystemExit):
            acceptance.parse_args([
                "--media", str(media), "--label", "bad-limit",
                "--max-session-posts", value,
            ])


@pytest.mark.parametrize("observe_recovery", [False, True])
def test_remote_channel_precheck_can_finish_before_session_observation(
        tmp_path, monkeypatch, observe_recovery):
    precheck_responses = []

    def on_start(page):
        def finish_precheck():
            # Single HLS sources continue to the session POST after this public response.
            page._request("GET", path="/channels", status=422)
            precheck_responses.append(422)
            page.open_session()
        page.schedule(20, finish_precheck)

    result, report, recording, _page, clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label=f"slow-precheck-{observe_recovery}", seconds=1,
        on_start=on_start, observe_recovery=observe_recovery)

    assert precheck_responses == [422]
    assert report["session_post_start_count"] == 1
    assert report["live_seconds_cap_reached"] is True
    assert report["operator_stop"]["trigger"] == "observation_cap"
    assert report["operator_stop"]["delete_status"] == 200
    assert report["metrics"]["cancellation"]["status"] == "observed"
    assert report["metrics"]["cancellation"]["evidence"]["delete_status"] == 200
    assert result["exit_ok"] is True
    assert recording["completion_reason"] == "cancelled"
    assert not recording["errors"]
    assert 21 <= clock["now"] - 100 < 21.5


@pytest.mark.parametrize(("remote", "deadline"), [(False, 15), (True, 35)])
def test_collector_bounds_a_genuinely_missing_session(tmp_path, monkeypatch, remote, deadline):
    media = None
    if not remote:
        media_path = tmp_path / "sample.wav"
        media_path.write_bytes(b"fixed local test input")
        media = str(media_path)
    result, report, recording, _page, clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label=f"missing-session-{remote}", seconds=1,
        on_start=lambda _page: None, media=media, observe_recovery=False)

    assert report["session_post_start_count"] == 0
    assert report["live_seconds_cap_reached"] is False
    assert result["exit_ok"] is False
    assert {error["type"] for error in recording["errors"]} == {"session_start_missing"}
    assert deadline <= clock["now"] - 100 < deadline + .5


def test_remote_response_budget_starts_after_delayed_precheck(tmp_path, monkeypatch):
    def on_start(page):
        page.schedule(20, lambda: page.open_session(response_status=None))

    result, report, recording, _page, clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label="missing-response-after-precheck", seconds=1,
        on_start=on_start, observe_recovery=False)

    assert report["session_post_start_count"] == 1
    assert result["exit_ok"] is False
    assert {error["type"] for error in recording["errors"]} == {"session_start_response_missing"}
    assert 35 <= clock["now"] - 100 < 35.5


def test_remote_precheck_still_stops_on_ui_error(tmp_path, monkeypatch):
    def on_start(page):
        page.schedule(.2, lambda: setattr(page, "status_is_error", True))

    result, report, recording, _page, clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label="precheck-ui-error", seconds=1,
        on_start=on_start, observe_recovery=False)

    assert report["session_post_start_count"] == 0
    assert result["exit_ok"] is False
    assert {error["type"] for error in recording["errors"]} == {"ui_fatal"}
    assert clock["now"] - 100 < 1


def test_remote_precheck_still_honors_operator_stop(tmp_path, monkeypatch):
    stop_file = tmp_path / "operator-stop"

    def on_start(page):
        page.schedule(1, lambda: stop_file.write_text("stop", encoding="utf-8"))

    _result, report, recording, _page, clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label="precheck-operator-stop", seconds=1,
        on_start=on_start, observe_recovery=False, stop_file=stop_file)

    assert report["session_post_start_count"] == 0
    assert report["operator_stop"]["trigger"] == "operator_signal"
    assert report["operator_stop"]["delete_status"] == 200
    assert not recording["errors"]
    assert 1 <= clock["now"] - 100 < 1.5




@pytest.mark.parametrize("save_failure", [True, False])
def test_runtime_audio_error_is_recorded_once_after_cleanup_failure(tmp_path, monkeypatch, save_failure):
    _result, report, _recording, page, _clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label=f"dedup-{save_failure}", seconds=1,
        on_start=lambda page: page.open_session(), playback_evidence=True,
        runtime_audio_failure=True, save_failure=save_failure,
        captured_audio={"signal_observed": False},
        browser_clock_samples=[{"now": 5000.0, "started": 5000.0},
                               {"now": 6000.0, "started": 5000.0}],
        monotonic_ns_samples=[1_000_000_000, 1_002_000_000, 2_000_000_000, 2_004_000_000])
    assert page.save_calls == 1
    assert sum(e["type"] == "playback_audio_capture_unavailable" for e in report["errors"]) == 1


@pytest.mark.parametrize("acoustic_sync", [True, False])
def test_output_clock_unavailable_blocks_both_capture_modes(tmp_path, monkeypatch, acoustic_sync):
    _result, report, _recording, page, _clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label=f"output-clock-{acoustic_sync}", seconds=1,
        on_start=lambda page: page.open_session(), playback_evidence=not acoustic_sync,
        acoustic_sync=acoustic_sync, installation={"output_clock_supported": False},
        browser_clock_samples=[{"now": 5000.0, "started": 5000.0}],
        monotonic_ns_samples=[1_000_000_000, 1_002_000_000, 2_000_000_000, 2_004_000_000])
    assert page.start_clicks == page.save_calls == report["session_post_start_count"] == 0
    assert any(e["type"] == "playback_capture_clock_unknown" for e in report["errors"])


def test_legacy_capture_stops_on_clock_failure_before_later_recorder_failure(tmp_path, monkeypatch):
    _result, report, _recording, page, clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label="legacy-clock", seconds=30, acoustic_sync=True,
        on_start=lambda page: page.open_session(), status_sequence=["clock_error", "recorder_error"])
    assert not page.active and clock["now"] < 105
    assert report["session_post_start_count"] == 1
    assert report["session_delete_statuses"] == [200]
    assert sum(e["type"] == "playback_capture_clock_unknown" for e in report["errors"]) == 1

@pytest.mark.parametrize("failure", ["graph", "clock", "output_clock"])
def test_preflight_capture_failure_never_starts_or_waits_for_download(tmp_path, monkeypatch, failure):
    result, report, recording, page, _clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label=f"preflight-{failure}", seconds=1,
        on_start=lambda page: page.open_session(), playback_evidence=True,
        installation=({"status": "audio_graph_unavailable"} if failure == "graph" else
                      {"output_clock_supported": False} if failure == "output_clock" else None),
        browser_clock_samples=[None] if failure == "clock" else [{"now": 5000.0, "started": 5000.0}],
        monotonic_ns_samples=[1_000_000_000, 1_002_000_000, 2_000_000_000, 2_004_000_000])
    assert result["exit_ok"] is False
    assert page.start_clicks == 0
    assert page.save_calls == 0
    assert report["session_post_start_count"] == 0
    assert any(error["type"] == ("playback_capture_clock_unknown" if failure in ("clock", "output_clock")
                                  else "playback_audio_capture_unavailable")
               for error in report["errors"])


def test_runtime_pixel_failure_stops_owned_session_once(tmp_path, monkeypatch):
    def start(page):
        page.open_session()
        page.caption = "subtitle"

    result, report, _recording, page, clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label="pixel-failure", seconds=30, on_start=start,
        playback_evidence=True, pixel_failure=True,
        browser_clock_samples=[{"now": 5000.0, "started": 5000.0},
                               {"now": 6000.0, "started": 5000.0}],
        monotonic_ns_samples=[1_000_000_000, 1_002_000_000, 2_000_000_000, 2_004_000_000])
    assert result["exit_ok"] is False
    assert not page.active
    assert clock["now"] < 105
    assert sum(e["type"] == "pixel_capture_unavailable" for e in report["errors"]) == 1
    assert report["operator_stop"]["delete_status"] == 200


def test_runtime_audio_failure_stops_owned_session(tmp_path, monkeypatch):
    result, report, _recording, page, clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label="audio-failure", seconds=30,
        on_start=lambda page: page.open_session(), playback_evidence=True, runtime_audio_failure=True,
        browser_clock_samples=[{"now": 5000.0, "started": 5000.0},
                               {"now": 6000.0, "started": 5000.0}],
        monotonic_ns_samples=[1_000_000_000, 1_002_000_000, 2_000_000_000, 2_004_000_000])
    assert result["exit_ok"] is False
    assert not page.active and clock["now"] < 105
    assert report["operator_stop"]["delete_status"] == 200
    assert any(e["type"] == "playback_audio_capture_unavailable" for e in report["errors"])


def test_runtime_output_clock_failure_stops_owned_session(tmp_path, monkeypatch):
    result, report, _recording, page, clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label="clock-failure", seconds=30,
        on_start=lambda page: page.open_session(), playback_evidence=True, runtime_clock_failure=True,
        browser_clock_samples=[{"now": 5000.0, "started": 5000.0},
                               {"now": 6000.0, "started": 5000.0}],
        monotonic_ns_samples=[1_000_000_000, 1_002_000_000, 2_000_000_000, 2_004_000_000])
    assert result["exit_ok"] is False
    assert not page.active and clock["now"] < 105
    assert report["operator_stop"]["delete_status"] == 200
    assert any(e["type"] == "playback_capture_clock_unknown" for e in report["errors"])

def test_long_observation_brackets_browser_clock_and_selects_actual_media_element(
        tmp_path, monkeypatch):
    def on_start(page):
        socket = page.open_session()
        page.schedule(0.3, lambda: socket.send({"type": "end", "reason": "completed"}))

    result, report, _recording, page, _clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label="clock-hls", seconds=0.2, on_start=on_start,
        playback_evidence=True,
        browser_clock_samples=[{"now": 5000.0, "started": 5000.0},
                               {"now": 6000.0, "started": 5000.0}],
        monotonic_ns_samples=[1_000_000_000, 1_002_000_000,
                              2_000_000_000, 2_004_000_000])
    evidence = report["playback_evidence"]

    assert getattr(page, "capture_target") == "player"
    assert evidence["purpose"] == "long_observation"
    assert evidence["acceptance_assessed"] is False
    assert evidence["sync_gate_passed"] is None
    assert evidence["clock_calibration"]["status"] == "calibrated"
    assert evidence["clock_calibration"]["sampler_origin_monotonic_ns"] == 1_001_000_000
    assert evidence["clock_calibration"]["origin_drift_ms"] == 1.0
    assert result["real_accuracy_tested"] is False
    assert report["acoustic_sync_assessed"] is False


def test_long_observation_fails_closed_when_clock_bracket_is_unknown(tmp_path, monkeypatch):
    def on_start(page):
        page.open_session()

    result, report, _recording, _page, _clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label="clock-unknown", seconds=0.1, on_start=on_start,
        playback_evidence=True,
        browser_clock_samples=[{"now": 5000.0, "started": 5000.0}, None],
        monotonic_ns_samples=[1_000_000_000, 1_002_000_000,
                              2_000_000_000, 2_004_000_000])

    assert result["exit_ok"] is False
    assert report["playback_evidence"]["clock_calibration"]["status"] == "capture_clock_unknown"
    assert any(error["type"] == "playback_capture_clock_unknown" for error in report["errors"])


@pytest.mark.parametrize("browser_clock_samples,monotonic_ns_samples", [
    ([{"now": 5000.0, "started": 5000.0}, {"now": 6000.0, "started": 5000.0}],
     [1_000_000_000, 1_100_000_000, 2_000_000_000, 2_004_000_000]),
    ([{"now": 5000.0, "started": 5000.0}, {"now": 5900.0, "started": 5000.0}],
     [1_000_000_000, 1_002_000_000, 2_000_000_000, 2_004_000_000]),
])
def test_long_observation_rejects_wide_clock_brackets_or_excessive_drift(
        tmp_path, monkeypatch, browser_clock_samples, monotonic_ns_samples):
    result, report, _recording, _page, _clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label="clock-invalid", seconds=0.1,
        on_start=lambda page: page.open_session(), playback_evidence=True,
        browser_clock_samples=browser_clock_samples,
        monotonic_ns_samples=monotonic_ns_samples)

    assert result["exit_ok"] is False
    assert report["playback_evidence"]["clock_calibration"]["status"] == "capture_clock_unknown"
    assert any(error["type"] == "playback_capture_clock_unknown" for error in report["errors"])


def test_long_local_playback_evidence_selects_audio_element(tmp_path, monkeypatch):
    media = tmp_path / "long.wav"
    media.write_bytes(b"synthetic local identity")

    def on_start(page):
        page.ended = True
        page.open_session().send({"type": "end", "reason": "completed"})

    _result, report, _recording, page, _clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label="clock-local", seconds=1, on_start=on_start,
        observe_recovery=False, media=str(media), playback_evidence=True,
        browser_clock_samples=[{"now": 5000.0, "started": 5000.0},
                               {"now": 6000.0, "started": 5000.0}],
        monotonic_ns_samples=[1_000_000_000, 1_002_000_000,
                              2_000_000_000, 2_004_000_000])

    assert getattr(page, "capture_target") == "audioEl"
    assert report["playback_evidence"]["media_element_id"] == "audioEl"


def test_long_playback_evidence_rejects_silent_or_wrong_element_capture(tmp_path, monkeypatch):
    result, report, _recording, _page, _clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label="silent-capture", seconds=0.1,
        on_start=lambda page: page.open_session(), playback_evidence=True,
        browser_clock_samples=[{"now": 5000.0, "started": 5000.0},
                               {"now": 6000.0, "started": 5000.0}],
        monotonic_ns_samples=[1_000_000_000, 1_002_000_000,
                              2_000_000_000, 2_004_000_000],
        captured_audio={"media_element_id": "audioEl", "signal_observed": False})

    assert result["exit_ok"] is False
    assert any(error["type"] == "playback_audio_capture_unavailable"
               for error in report["errors"])


def _retry_error(socket):
    socket.send({"type": "error", "failure_category": "network", "retryable": True})


def test_opt_in_observation_tracks_recovery_generation_and_keeps_original_cap(
        tmp_path, monkeypatch):
    def on_start(page):
        page.open_socket(
            "ws://127.0.0.1:8002/share/TEST_ONLY_SHARE_CAPABILITY/ws?viewer_id=private")
        first = page.open_session()
        first.send({"type": "subtitle", "beg": 0, "end": 1, "text": "First cue",
                    "is_final": True, "sentence_id": "same-id", "revision": 1})
        _retry_error(first)
        page.retry_visible = True
        page.schedule(1.1, lambda: reconnect(page))

        def reconnect(target):
            second = target.open_session()
            target.retry_visible = False
            target.caption = "Recovered cue"
            second.send({"type": "subtitle", "beg": 1, "end": 2, "text": "Recovered cue",
                         "is_final": True, "sentence_id": "same-id", "revision": 1})
            # A delayed end from the old socket must not terminate the new generation.
            target.schedule(0.2, lambda: first.send({"type": "end", "reason": "error"}))

    result, report, recording, _page, clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label="recovery-cap", seconds=1.5, on_start=on_start)

    assert report["session_post_start_count"] == 2
    assert report["live_seconds_cap_reached"] is True
    assert report["operator_stop"]["trigger"] == "observation_cap"
    assert result["recording_status"] == "failed"
    assert result["exit_ok"] is False
    assert result["real_accuracy_tested"] is False
    assert recording["metadata"]["observe_recovery"] is True
    caption_events = [event for event in recording["events"]
                      if event["type"] == "subtitle" and event.get("provider_sentence_id")]
    assert [(event["connection_generation"], event["provider_sentence_id"], event["sentence_id"])
            for event in caption_events] == [
                (1, "same-id", "generation-1:same-id"),
                (2, "same-id", "generation-2:same-id"),
            ]
    assert any(error.get("type") == "recognition_error"
               and error.get("connection_generation") == 1 for error in recording["errors"])
    assert recording["completion_reason"] == "cancelled"
    assert clock["now"] - 100.0 <= 1.7
    artifact_text = (tmp_path / "recovery-cap.recording.json").read_text(encoding="utf-8")
    assert "TEST_ONLY" not in artifact_text
    assert "TEST_ONLY_MEDIA_CAPABILITY" not in artifact_text


@pytest.mark.parametrize("retryable", [False, None])
def test_opt_in_observation_stops_on_nonretryable_or_missing_retryability(
        tmp_path, monkeypatch, retryable):
    def on_start(page):
        socket = page.open_session()
        event = {"type": "error", "failure_category": "authentication"}
        if retryable is not None:
            event["retryable"] = retryable
        socket.send(event)

    result, report, recording, _page, clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label=f"fatal-{retryable}", seconds=10,
        on_start=on_start)

    assert report["session_post_start_count"] == 1
    assert report["live_seconds_cap_reached"] is False
    assert result["recording_status"] == "failed"
    assert result["exit_ok"] is False
    assert recording["errors"][0]["retryable"] is retryable
    assert clock["now"] - 100.0 < 0.3


@pytest.mark.parametrize(("sdk_kind", "sdk_source", "expected"), [
    (kind, "dashscope_exception_type", {
        "sdk_failure_kind": kind, "sdk_failure_source": "dashscope_exception_type",
    }) for kind in ("timeout", "connection", "protocol")
] + [
    ("private-key-and-transcript", "private-exception-class", {}),
    ({"message": "private-key-and-transcript"}, ["private-exception-class"], {}),
])
def test_collector_preserves_only_allowlisted_sdk_diagnostics_in_recording_and_report(
        tmp_path, monkeypatch, sdk_kind, sdk_source, expected):
    def on_start(page):
        page.open_session().send({
            "type": "error", "failure_category": "unknown", "retryable": False,
            "sdk_failure_kind": sdk_kind, "sdk_failure_source": sdk_source,
            "message": "private-key-and-transcript",
            "provider_code": "private-provider-code", "exception": "private-exception-class",
        })

    result, report, recording, _page, _clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label="sdk-diagnostic", seconds=10, on_start=on_start)

    assert result["recording_status"] == "failed"
    assert result["exit_ok"] is False
    assert report["session_post_start_count"] == 1
    saved_event = next(event for event in recording["events"] if event["type"] == "error")
    assert saved_event["message_present"] is True
    for item in (saved_event, next(error for error in recording["errors"]
                                  if error["type"] == "recognition_error"),
                 next(error for error in report["errors"]
                      if error["type"] == "recognition_error")):
        assert item["failure_category"] == "unknown"
        assert item["retryable"] is False
        assert {name: item[name] for name in ("sdk_failure_kind", "sdk_failure_source")
                if name in item} == expected
    for suffix in ("recording", "report"):
        assert "private" not in (tmp_path / f"sdk-diagnostic.{suffix}.json").read_text()


def test_opt_in_observation_stops_when_manual_retry_ui_persists_after_recovery_budget(
        tmp_path, monkeypatch):
    def on_start(page):
        first = page.open_session()
        _retry_error(first)
        first.send({"type": "end", "reason": "error"})
        page.retry_visible = True
        page.schedule(1.0, lambda: failed_retry(page, 2))

    def failed_retry(page, generation):
        socket = page.open_session()
        _retry_error(socket)
        page.retry_visible = True
        if generation == 2:
            socket.send({"type": "end", "reason": "error"})
            page.retry_visible = True
            page.schedule(2.0, lambda: failed_retry(page, 3))
        else:
            # The real live UI leaves the retry button visible after its budget is exhausted.
            page.status = "recognition recovery exhausted"

    result, report, recording, _page, clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label="recovery-budget", seconds=10, on_start=on_start)

    assert report["session_post_start_count"] == 3
    assert report["live_seconds_cap_reached"] is False
    assert result["recording_status"] == "failed"
    assert result["exit_ok"] is False
    assert len([error for error in recording["errors"]
                if error.get("type") == "recognition_error"]) == 3
    assert clock["now"] - 100.0 < 7.0


@pytest.mark.parametrize("observe_recovery,local", [(False, False), (True, False), (False, True)])
def test_observation_stops_on_terminal_manual_retry_ui_and_keeps_delete_evidence(
        tmp_path, monkeypatch, observe_recovery, local):
    def on_start(page):
        page.open_session()
        page.schedule(0.2, lambda: media_recovery_exhausted(page))

    def media_recovery_exhausted(page):
        # showCaptionRecovery cancels the session, awaits its DELETE, then hides Stop.
        page._request("DELETE")
        page.active = False
        page.retry_visible = True
        page.status = "media recovery exhausted"

    media = None
    if local:
        media_file = tmp_path / "input.mp4"
        media_file.write_bytes(b"synthetic parser-only input")
        media = str(media_file)
    result, report, recording, _page, clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label="media-recovery-exhausted", seconds=5,
        on_start=on_start, observe_recovery=observe_recovery, media=media)

    assert report["live_seconds_cap_reached"] is False
    assert report["operator_stop"]["requested"] is False
    assert report["operator_stop"]["trigger"] is None
    assert report["session_delete_statuses"] == [200]
    assert recording["metadata"]["session_delete_statuses"] == [200]
    assert recording["metadata"]["operator_stop"]["requested"] is False
    assert any(error["type"] == "ui_recovery_exhausted"
               for error in recording["errors"])
    assert not any(error["type"] == "live_stop_delete_unconfirmed"
                   for error in recording["errors"])
    assert result["recording_status"] == "failed"
    assert result["exit_ok"] is False
    assert clock["now"] - 100.0 < 1.0


def test_observe_recovery_option_is_remote_only(tmp_path):
    remote = acceptance.parse_args([
        "--media", "https://media.test/live.m3u8", "--label", "remote",
        "--observe-recovery",
    ])
    assert remote.observe_recovery is True

    local = tmp_path / "sample.wav"
    local.write_bytes(b"synthetic parser-only input")
    with pytest.raises(SystemExit):
        acceptance.parse_args([
            "--media", str(local), "--label", "local", "--observe-recovery",
        ])


def test_default_collection_still_stops_on_retryable_error(tmp_path, monkeypatch):
    def on_start(page):
        socket = page.open_session()
        _retry_error(socket)
        page.schedule(1.0, lambda: page.open_session())

    result, report, recording, _page, clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label="default-stop", seconds=10,
        on_start=on_start, observe_recovery=False)

    assert report["session_post_start_count"] == 1
    assert report["live_seconds_cap_reached"] is False
    assert result["recording_status"] == "failed"
    assert result["exit_ok"] is False
    assert "observe_recovery" not in recording["metadata"]
    assert "connection_generation" not in recording["events"][0]
    assert clock["now"] - 100.0 < 0.3


@pytest.mark.parametrize("unmute", [True, False])
def test_actual_player_capture_respects_start_unmute_lifecycle(tmp_path, unmute):
    import functools
    import math
    import threading
    from fractions import Fraction
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

    import av
    import numpy as np
    from playwright.sync_api import sync_playwright
    from browser_acoustic_capture import install_audio_capture, save_audio_capture
    from e2e_original_release import launch_browser

    media = tmp_path / "source.mp4"
    with av.open(str(media), "w") as output:
        video = output.add_stream("libx264", rate=10)
        video.width, video.height, video.pix_fmt = 160, 90, "yuv420p"
        video.options = {"preset": "ultrafast"}
        audio = output.add_stream("aac", rate=16000)
        audio.layout = "mono"
        for index in range(30):
            frame = av.VideoFrame.from_ndarray(np.zeros((90, 160, 3), dtype=np.uint8), format="rgb24")
            frame.pts, frame.time_base = index, Fraction(1, 10)
            for packet in video.encode(frame):
                output.mux(packet)
            signal = .3 * np.sin(2 * math.pi * 440 * (np.arange(1600) + index * 1600) / 16000)
            frame = av.AudioFrame.from_ndarray(signal.astype(np.float32)[None, :], format="fltp", layout="mono")
            frame.sample_rate = 16000
            frame.pts, frame.time_base = index * 1600, Fraction(1, 16000)
            for packet in audio.encode(frame):
                output.mux(packet)
        for stream in (video, audio):
            for packet in stream.encode(None):
                output.mux(packet)
    (tmp_path / "index.html").write_text('''<video id="player" muted src="source.mp4"></video>
        <audio id="audioEl"></audio><button id="start">Start</button>
        <script>window.__realAcceptanceSampler = {started: performance.now()};
        document.querySelector('#start').onclick = async () => {
          await new Promise(resolve => setTimeout(resolve, 50));
          if (UNMUTE) document.querySelector('#player').muted = false;
          await document.querySelector('#player').play();
        };</script>'''.replace("UNMUTE", "true" if unmute else "false"), encoding="utf-8")
    handler = functools.partial(SimpleHTTPRequestHandler, directory=str(tmp_path))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with sync_playwright() as playwright:
            browser = launch_browser(playwright)
            try:
                page = browser.new_page(accept_downloads=True)
                page.goto(f"http://127.0.0.1:{server.server_port}/index.html")
                installation = install_audio_capture(page, "player")
                assert installation["status"] == "installed"
                assert installation["media_element_muted"] is True
                page.locator("#start").click()
                page.wait_for_timeout(1500)
                result = save_audio_capture(page, tmp_path / "captured.webm", tmp_path)
                assert result["status"] == "captured"
                assert result["media_element_id"] == "player"
                assert result["media_element_muted"] is (not unmute)
                assert result["signal_observed"] is unmute
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_audio_capture_reports_recorder_failure_after_clock_failure():
    from browser_acoustic_capture import install_audio_capture
    from e2e_original_release import launch_browser
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = launch_browser(playwright)
        try:
            page = browser.new_page()
            page.set_content('<audio id="audioEl"></audio><video id="player"></video>'
                             '<button id="start">Start</button>')
            page.evaluate('''() => {
              window.__realAcceptanceSampler = {started: performance.now()};
              window.AudioContext = class {
                constructor() { this.state = 'running'; this.sampleRate = 16000; this.currentTime = 0; }
                createMediaElementSource() { return {connect() {}}; }
                createMediaStreamDestination() { return {stream: {}}; }
                createAnalyser() { return {fftSize: 1024, connect() {}, getFloatTimeDomainData() {}}; }
                getOutputTimestamp() { throw Error('clock failure'); }
                resume() { return Promise.resolve(); }
              };
              window.MediaRecorder = class extends EventTarget {
                static isTypeSupported() { return true; }
                constructor() { super(); window.testRecorder = this; this.state = 'inactive'; }
                start() { this.state = 'recording'; this.dispatchEvent(new Event('start')); }
              };
            }''')
            assert install_audio_capture(page)["status"] == "installed"
            page.locator("#start").click()
            page.wait_for_function("window.__acousticCapture.status() === 'clock_error'")
            page.evaluate("() => window.testRecorder.dispatchEvent(new Event('error'))")
            assert page.evaluate("() => window.__acousticCapture.status()") == "recorder_error"
        finally:
            browser.close()


@pytest.mark.parametrize("video_ends", [False, True])
def test_completed_remote_observation_includes_buffered_tail_until_eof_or_cap(
        tmp_path, monkeypatch, video_ends):
    def on_start(page):
        socket = page.open_session()
        def recognition_finished():
            page.active = False
            socket.send({"type": "end", "reason": "completed"})
        page.schedule(0.2, recognition_finished)
        page.schedule(1.0, lambda: setattr(page, "caption", "Buffered final sentence."))
        if video_ends:
            page.schedule(1.4, lambda: setattr(page, "ended", True))

    result, report, _recording, _page, clock = _run_collect_with_fake_browser(
        monkeypatch, tmp_path, label="completed-tail", seconds=2, on_start=on_start,
        observe_recovery=False, observe_completed_playback=True)
    assert result["recording_status"] == "completed"
    assert any(s["visible_text"] == "Buffered final sentence." for s in report["timeline_samples"])
    assert report["video_eof_observed"] is video_ends
    assert report["live_seconds_cap_reached"] is not video_ends
    assert report["session_post_start_count"] == 1
    assert report["session_delete_statuses"] == []
    assert 1.4 <= clock["now"] - 100 < 2.5
