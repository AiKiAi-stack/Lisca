"""Collect bounded real-player evidence through the configured WebUI.

The collector never configures recognition credentials or alters service routes.
Local files run to both video EOF and the normal recognition end event. HTTP(S)
sources stop at ``--seconds`` and are recorded as cancelled by that cap.
``--observe-recovery`` is remote-only; it samples through retryable UI recovery
within the same cap, while retaining every error and a failed run status.
``--observe-completed-playback`` keeps remote playback observation after normal
recognition completion until media EOF or the same observation cap.
``--capture-readability-video`` records the actual 1280x800 viewport as WebM for
later readability review; it is off by default.
"""
import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "browser"))

from e2e_original_release import launch_browser, snapshot, stop_if_active
from run_original_acceptance import (
    file_identity,
    redact_recording,
    redact_text,
    sha256_file,
    write_recording,
)
from score_original_acceptance import score
from sampling_continuity import analyze as analyze_sampling_continuity
from playwright.sync_api import sync_playwright
from browser_acoustic_capture import (
    capture_visible_screenshot,
    install_audio_capture,
    save_audio_capture,
)


BASE = "http://127.0.0.1:8002"
EVENT_FIELDS = {
    "subtitle": ("beg", "end", "text", "words", "is_final", "sentence_id",
                 "revision", "translated"),
    "caption_remove": ("beg", "sentence_id", "revision"),
    "preview": ("beg", "end", "text", "sentence_id", "words", "source_text",
                "source_start", "source_end", "commit_reason", "commit_id", "revision", "is_final"),
    "timeline": ("audio_pts",),
    "buffer": ("play_at", "local_silence_from", "local_silence_through"),
    "ready": ("delay", "start_at", "original", "buffered", "silent", "prepared",
              "progressive", "prepare_ahead_sec"),
    "status": ("caption_state", "sentence_id", "message"),
    "error": ("failure_category", "retryable", "sdk_failure_kind", "sdk_failure_source"),
    "end": ("reason",),
}
SDK_FAILURE_VALUES = {
    "sdk_failure_kind": ("timeout", "connection", "protocol"),
    "sdk_failure_source": ("dashscope_exception_type",),
}
URL_PATTERN = re.compile(r"(?i)\b(?:https?|wss?)://[^\s<>\"']+")
BEARER_PATTERN = re.compile(r"(?i)\bbearer\s+[a-z0-9._~+/-]+=*")
PROVIDER_KEY_PATTERN = re.compile(r"(?i)\bsk-[a-z0-9_-]{16,}\b")
RECOVERY_BACKOFF_GRACE_SECONDS = 2.5
CAPTURE_CLOCK_MAX_ESTIMATED_UNCERTAINTY_MS = 50
CAPTURE_CLOCK_MAX_ORIGIN_DRIFT_MS = 50
CAPTURE_VIEWPORT = {"width": 1280, "height": 800}
READABILITY_VIDEO_FPS = 25
CAPTURE_CLOCK_READ = r"""() => {
  const started = window.__realAcceptanceSampler?.started;
  return {now: performance.now(), started: Number.isFinite(started) ? started : null};
}"""
SENSITIVE_NAMES = {
    "api_key", "access_token", "refresh_token", "token", "session", "session_id",
    "session_token", "password", "passwd", "secret", "credential", "authorization",
    "cookie", "signature", "sig", "auth", "url", "source_url", "websocket_url",
}


def safe_remote_source(value):
    """Keep only the remote origin; paths and query strings can be capabilities."""
    try:
        parts = urlsplit(str(value))
        host = parts.hostname
        port = parts.port
    except (TypeError, ValueError):
        return "[redacted-media-url]"
    if parts.scheme.lower() not in ("http", "https") or not host:
        return "[redacted-media-url]"
    host = f"[{host}]" if ":" in host else host
    authority = f"{host}:{port}" if port else host
    return f"{parts.scheme.lower()}://{authority}/[redacted-media-url]"


def _is_remote_hls_source(value):
    try:
        parts = urlsplit(str(value))
        return (parts.scheme.lower() in ("http", "https") and bool(parts.hostname)
                and parts.path.lower().endswith(".m3u8"))
    except (TypeError, ValueError):
        return False


def sanitize_text(value):
    def replace_url(match):
        candidate = match.group(0)
        suffix = ""
        while candidate and candidate[-1] in ".,;:!?)}]":
            suffix = candidate[-1] + suffix
            candidate = candidate[:-1]
        return safe_remote_source(candidate) + suffix

    text = URL_PATTERN.sub(replace_url, str(value))
    text = redact_text(text)
    text = BEARER_PATTERN.sub("Bearer [redacted]", text)
    return PROVIDER_KEY_PATTERN.sub("[redacted]", text)


def _safe_value(value):
    if isinstance(value, str):
        return sanitize_text(value)
    if isinstance(value, list):
        return [_safe_value(item) for item in value]
    if isinstance(value, tuple):
        return [_safe_value(item) for item in value]
    if isinstance(value, dict):
        safe = {}
        for key, item in value.items():
            name = str(key)
            normalized = name.lower().replace("-", "_")
            if (normalized in SENSITIVE_NAMES
                    or normalized.endswith(("_token", "_secret", "_password", "_credential",
                                            "_authorization", "_cookie", "_signature", "_auth"))):
                safe[name] = "[redacted]"
            else:
                safe[sanitize_text(name)] = _safe_value(item)
        return safe
    return value


def sanitize_ws_event(event, observed_after_ms):
    """Keep scorer-relevant public events while dropping transport capabilities."""
    if not isinstance(event, dict):
        return None
    event_type = event.get("type")
    if event_type not in EVENT_FIELDS:
        return None
    safe = {"type": event_type}
    for name in EVENT_FIELDS[event_type]:
        if name in event:
            value = event[name]
            if name in SDK_FAILURE_VALUES:
                # pylint: disable=unidiomatic-typecheck
                if type(value) is str and value in SDK_FAILURE_VALUES[name]:
                    safe[name] = value
            else:
                safe[name] = _safe_value(value)
    if event_type == "error":
        # Provider text can echo account data; retain only fixed diagnostics and its presence.
        safe["message_present"] = bool(event.get("message")) or event.get("message_present") is True
    safe["observed_after_ms"] = max(0, round(float(observed_after_ms)))
    return safe


def _safe_sentence_identifier(value):
    if isinstance(value, str):
        return sanitize_text(value)
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    return None


def _endpoint_category(method, path):
    method = str(method).upper()
    if path == "/share/start" and method == "POST":
        return "share_start"
    elif path == "/api/cloud/sessions" and method == "POST":
        return "session_start"
    elif re.fullmatch(r"/api/cloud/sessions/[^/]+", path) and method == "DELETE":
        return "session_stop"
    return "other"


def classify_http_response(method, path, status):
    category = _endpoint_category(method, path)
    diagnostic = ({"type": "http_response_error", "endpoint_category": category,
                   "status": int(status)} if int(status) >= 400 else None)
    failure = ({"type": "session_start_http_error", "status": int(status)}
               if category == "session_start" and not 200 <= int(status) < 300 else None)
    return diagnostic, failure


def classify_runtime_error(source, message=""):
    if source == "console":
        return "diagnostic", {"type": "console_error", "message": sanitize_text(message)}
    if source == "page":
        return "failure", {"type": "page_error", "message": sanitize_text(message)}
    return "failure", {"type": "websocket_transport_error"}


def fatal_player_sample(sample):
    code = sample.get("media_error_code") or 0
    if code:
        return {"type": "media_error", "code": int(code)}
    if sample.get("status_is_error"):
        return {"type": "ui_fatal"}
    return None


SAMPLER_START = r"""() => {
  if (window.__realAcceptanceSampler) return;
  const state = {samples: [], started: performance.now(), timer: null};
  const sample = () => {
    const video = document.querySelector('#player');
    const caption = document.querySelector('#current');
    const status = document.querySelector('#status');
    const retry = document.querySelector('#retryCaptions');
    const stop = document.querySelector('#stop');
    if (!video || !caption || !status) return;
    const css = getComputedStyle(caption);
    const lineHeight = parseFloat(css.lineHeight) || parseFloat(css.fontSize) * 1.3;
    const padding = parseFloat(css.paddingTop) + parseFloat(css.paddingBottom);
    let bufferedAhead = 0;
    for (let i = 0; i < video.buffered.length; i++) {
      if (video.buffered.start(i) <= video.currentTime && video.buffered.end(i) >= video.currentTime) {
        bufferedAhead = video.buffered.end(i) - video.currentTime;
        break;
      }
    }
    const text = caption.innerText || '';
    state.samples.push({
      observed_after_ms: Math.round(performance.now() - state.started),
      media_time: Number.isFinite(video.currentTime) ? video.currentTime : null,
      duration: Number.isFinite(video.duration) ? video.duration : null,
      ended: video.ended,
      paused: video.paused,
      seeking: video.seeking,
      ready_state: video.readyState,
      network_state: video.networkState,
      media_error_code: video.error ? video.error.code : 0,
      buffering: !video.paused && !video.ended && video.readyState < HTMLMediaElement.HAVE_FUTURE_DATA,
      buffered_ahead_seconds: bufferedAhead,
      visible_text: text,
      visible: !!text.trim() && !/(正在准备字幕|跳转中|正在跳转)/.test(text.trim())
        && !/^(⏳|⚠)/.test(text.trim())
        && caption.getClientRects().length > 0,
      status: status.innerText || '',
      status_is_error: status.classList.contains('err') || caption.classList.contains('err'),
      retry_visible: !!retry && !retry.hidden && retry.getClientRects().length > 0,
      stop_visible: !!stop && !stop.hidden && getComputedStyle(stop).display !== 'none'
        && stop.getClientRects().length > 0,
      line_count: text.trim() ? (caption.scrollHeight - padding) / lineHeight : 0,
      clipped: caption.scrollWidth > caption.clientWidth + 1,
      height_clipped: caption.scrollHeight > caption.clientHeight + 1
    });
  };
  state.drain = () => state.samples.splice(0, state.samples.length);
  state.stop = () => { if (state.timer) clearInterval(state.timer); state.timer = null; sample(); };
  window.__realAcceptanceSampler = state;
  sample();
  state.timer = setInterval(sample, 50);
}"""


def drain_samples(page):
    try:
        samples = page.evaluate("() => window.__realAcceptanceSampler?.drain() || []")
    except Exception:
        return []
    return [_safe_value(sample) for sample in samples]


def write_browser_recording(media_path, output_path, events, status, completion_signal,
                            completion_reason, errors, started_at, started, metadata,
                            source_before=None):
    safe_events = []
    for source_event in events:
        if not isinstance(source_event, dict):
            continue
        event = sanitize_ws_event(source_event, source_event.get("observed_after_ms", 0))
        if event is None:
            continue
        generation = source_event.get("connection_generation")
        if isinstance(generation, int) and not isinstance(generation, bool) and generation > 0:
            event["connection_generation"] = generation
        if "provider_sentence_id" in source_event:
            sentence_id = _safe_sentence_identifier(source_event["provider_sentence_id"])
            if sentence_id is not None:
                event["provider_sentence_id"] = sentence_id
        safe_events.append(event)
    result = write_recording(
        media_path, output_path, safe_events, status, completion_signal, completion_reason,
        [_safe_value(error) for error in errors], started_at, started,
        metadata=_safe_value(metadata), source_before=source_before,
    )
    result.update({
        "simulated_recognition": False,
        "real_accuracy_tested": False,
        "acoustic_sync_assessed": False,
        "user_audio_heard": False,
        "human_reference_reviewed": False,
    })
    result = redact_recording(result)
    Path(output_path).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def _write_json(path, value):
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    safe = redact_recording(value)
    destination.write_text(json.dumps(safe, ensure_ascii=False, indent=2), encoding="utf-8")
    return safe


def parse_checkpoints(value):
    if not value:
        return []
    try:
        result = [float(item.strip()) for item in value.split(",") if item.strip()]
    except ValueError as exc:
        raise argparse.ArgumentTypeError("checkpoints must be comma-separated seconds") from exc
    if any(not math.isfinite(item) or item < 0 for item in result):
        raise argparse.ArgumentTypeError("checkpoints must be finite non-negative seconds")
    return sorted(set(result))


def _take_checkpoint(page, seconds, started, screenshot_path):
    video = page.locator("#player")
    duration = video.evaluate("video => Number.isFinite(video.duration) ? video.duration : null")
    if duration is None or seconds > duration:
        return {"target_seconds": seconds, "status": "outside_media_duration", "duration": duration}
    video.evaluate("(video, time) => { video.pause(); video.currentTime = time; }", seconds)
    try:
        page.wait_for_function(
            "time => { const v=document.querySelector('#player'); return !v.seeking && Math.abs(v.currentTime-time)<=0.1; }",
            arg=seconds, timeout=5000,
        )
    except Exception:
        pass
    page.wait_for_timeout(100)
    page.evaluate("() => new Promise(requestAnimationFrame)")
    visible = snapshot(page)
    media_time = visible.get("time")
    page.screenshot(path=str(screenshot_path), mask=[page.locator("#url")])
    return {
        "target_seconds": seconds,
        "observed_after_ms": round((time.monotonic() - started) * 1000),
        "media_time": media_time,
        "sampling_tolerance_seconds": 0.1,
        "within_sampling_tolerance": (media_time is not None and abs(media_time - seconds) <= 0.1),
        "paused": visible.get("paused"),
        "visible_text": sanitize_text(visible.get("text", "")),
        "status": sanitize_text(visible.get("status", "")),
        "line_count": visible.get("lines"),
        "clipped": visible.get("clipped"),
        "screenshot_path": str(screenshot_path),
        "screenshot_written": screenshot_path.exists() and screenshot_path.stat().st_size > 0,
    }


def _metric(status, reason, evidence=None):
    return {"status": status, "reason": reason, "evidence": evidence or {}}


def _source_binding(recording):
    """Report why a local input cannot anchor source-bound metrics, if it cannot."""
    if recording.get("source_kind") != "local_file":
        return None, None, None
    if recording.get("input_unchanged") is True:
        return None, None, None
    evidence = {
        "source_kind": "local_file",
        "input_unchanged": recording.get("input_unchanged"),
        "input_sha256": recording.get("input_sha256"),
        "input_sha256_after": recording.get("input_sha256_after"),
        "input_identity_before": recording.get("input_identity_before"),
        "input_identity_after": recording.get("input_identity_after"),
    }
    if evidence["input_identity_before"] is None:
        return "unknown", "local input identity was not recorded before observation", evidence
    if evidence["input_identity_after"] is None:
        return "unknown", "local input identity could not be read after observation", evidence
    if (evidence["input_identity_after"] != evidence["input_identity_before"]
            or evidence["input_sha256"] != evidence["input_sha256_after"]):
        return "failed", "local input changed during observation", evidence
    return "unknown", "local input identity could not be confirmed", evidence


def build_metric_evidence(*, browser_observed, sampling_valid, remote=None,
                          samples, checkpoints, checkpoints_requested,
                          session_post_start_count, operator_stop,
                          recording=None, acoustic_sync_assessed=False,
                          checkpoint_post_delta=None):
    """Separate directly observed facts from metrics that need time-sensitive evidence."""
    if recording is not None:
        remote = recording.get("source_kind") == "remote_stream"
    else:
        remote = bool(remote)
    binding_status, binding_reason, binding_evidence = _source_binding(recording or {})
    ended_samples = [sample for sample in samples if sample.get("ended") is True]
    if not browser_observed:
        media_eof = _metric("unknown", "browser observation did not start")
    elif binding_status:
        media_eof = _metric(
            binding_status, f"media EOF is not source-bound: {binding_reason}",
            binding_evidence)
    elif ended_samples:
        last = ended_samples[-1]
        media_eof = _metric("observed", "direct media-ended sample", {
            "observed_after_ms": last.get("observed_after_ms"),
            "media_time": last.get("media_time"),
            "duration": last.get("duration"),
        })
    elif not samples:
        media_eof = _metric("unknown", "no DOM samples were observed")
    elif remote:
        media_eof = _metric("unknown", "remote observation ended before media EOF")
    else:
        media_eof = _metric("failed", "local media EOF was not observed")

    if not browser_observed:
        cache_jump = _metric("unknown", "browser observation did not start")
    elif binding_status:
        cache_jump = _metric(
            binding_status, f"cache jump is not source-bound: {binding_reason}",
            binding_evidence)
    elif not checkpoints:
        reason = ("cache jump checkpoints were requested but no complete evidence "
                  "was collected" if checkpoints_requested
                  else "no cache jump checkpoints were requested")
        cache_jump = _metric("unknown", reason)
    else:
        failures, unknowns, evidence = [], [], []
        for item in checkpoints:
            media_time = item.get("media_time")
            target = item.get("target_seconds")
            tolerance = item.get("sampling_tolerance_seconds")
            within = item.get("within_sampling_tolerance")
            session_delta = item.get("session_post_delta")
            evidence.append({
                "target_seconds": target,
                "media_time": media_time,
                "sampling_tolerance_seconds": tolerance,
                "within_sampling_tolerance": within,
                "screenshot_path": item.get("screenshot_path"),
                "screenshot_written": item.get("screenshot_written"),
                "visible_text": item.get("visible_text"),
                "paused": item.get("paused"),
                "session_post_delta": session_delta,
            })
            if target is None or media_time is None or within is None:
                unknowns.append("checkpoint target time or tolerance is missing")
            elif within is not True:
                failures.append("checkpoint media time is outside target tolerance")
            if item.get("screenshot_written") is not True:
                unknowns.append("checkpoint screenshot is missing")
            if session_delta is None:
                unknowns.append("checkpoint session ledger is missing")
            elif session_delta != 0:
                failures.append("a recognition session started during the cache jump")
        if checkpoint_post_delta not in (None, 0):
            failures.append("a recognition session started after the cache jumps")
        if failures:
            cache_jump = _metric("failed", "; ".join(dict.fromkeys(failures)),
                                 {"checkpoints": evidence})
        elif unknowns:
            cache_jump = _metric("unknown", "; ".join(dict.fromkeys(unknowns)),
                                 {"checkpoints": evidence})
        else:
            cache_jump = _metric("observed",
                                 "each checkpoint matched its target with a screenshot "
                                 "and no new recognition session",
                                 {"checkpoints": evidence})

    if browser_observed:
        session_count = _metric("observed", "recognition session request ledger", {
            "count": session_post_start_count, "source": "request_ledger"})
    else:
        session_count = _metric("unknown", "browser observation did not start")

    delete_status = operator_stop.get("delete_status")
    if (operator_stop.get("requested") is not True
            or operator_stop.get("trigger") == "collector_cleanup"):
        cancellation = _metric("unknown", "cancellation was not requested")
    elif type(delete_status) is int:
        succeeded = 200 <= delete_status < 300
        cancellation = _metric(
            "observed" if succeeded else "failed",
            "DELETE response received" if succeeded else "DELETE response was not successful",
            {"delete_status": delete_status, "trigger": operator_stop.get("trigger")},
        )
    else:
        cancellation = _metric("failed", "requested cancellation has no DELETE response")

    gaps = [after_sample["observed_after_ms"] - before_sample["observed_after_ms"]
            for before_sample, after_sample in zip(samples, samples[1:])]
    max_gap = max(gaps, default=0)
    if not browser_observed:
        continuity = _metric("unknown", "browser observation did not start")
    elif binding_status:
        continuity = _metric(
            binding_status, f"continuity is not source-bound: {binding_reason}",
            binding_evidence)
    elif not sampling_valid:
        continuity = _metric(
            "unknown",
            "DOM sampling exceeded the 100 ms maximum interval; "
            "time-sensitive continuity remains unknown",
            {"sample_count": len(samples), "max_observed_gap_ms": round(max_gap, 1)},
        )
    elif len(samples) < 2:
        continuity = _metric("unknown", "fewer than two DOM samples were observed")
    elif not any(not sample.get("paused") for sample in samples):
        continuity = _metric("unknown", "no playing DOM sample was observed")
    else:
        continuity = _metric("observed", "valid DOM sampling covers playback", {
            "sample_count": len(samples),
            "max_observed_gap_ms": round(max_gap, 1),
            "paused_sample_count": sum(sample.get("paused") is True for sample in samples),
            "buffering_sample_count": sum(
                sample.get("buffering") is True for sample in samples),
            "seeking_sample_count": sum(sample.get("seeking") is True for sample in samples),
        })

    visible = [sample for sample in samples if sample.get("visible") is True]
    readability = _metric(
        "unknown",
        "DOM layout samples do not establish an independent readability result",
        {"visible_sample_count": len(visible),
         "overflow_sample_count": sum(
             (sample.get("line_count") or 0) > 2.1 or sample.get("clipped")
             or sample.get("height_clipped") for sample in visible)},
    )

    sync = _metric(
        "unknown",
        "no independent acoustic sync assessment; use the independent acoustic scorer",
        {"scorer": "tests/acceptance/score_acoustic_acceptance.py",
         "acoustic_sync_assessed": acoustic_sync_assessed},
    )

    coverage = _metric("unknown",
                       "no independent audible-speech reference for caption coverage")
    resources = _metric("unknown", "no independent resource record was supplied")

    return {
        "media_eof": media_eof,
        "cache_jump": cache_jump,
        "session_count": session_count,
        "cancellation": cancellation,
        "continuity": continuity,
        "readability": readability,
        "sync": sync,
        "coverage": coverage,
        "resources": resources,
    }


def _result_paths(output_dir, label):
    destination = Path(output_dir).expanduser()
    return (destination / f"{label}.recording.json",
            destination / f"{label}.report.json",
            destination / f"{label}.score.json")


def _candidate_identity():
    try:
        revision = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, check=True, capture_output=True,
            text=True, timeout=3,
        ).stdout.strip()
        dirty = bool(subprocess.run(
            ["git", "status", "--porcelain"], cwd=ROOT, check=True, capture_output=True,
            text=True, timeout=3,
        ).stdout.strip())
        return revision, dirty
    except (OSError, subprocess.SubprocessError):
        return None, None


def _calibrate_capture_clock(page, calibration, edge):
    calibration = calibration or {
        "method": "bracketed_same_host_monotonic_to_browser_performance_clock",
        "uncertainty_estimate": "ceil((bracket_ms / 2 + 1 ms) to 0.001 ms)",
        "maximum_estimated_uncertainty_ms": CAPTURE_CLOCK_MAX_ESTIMATED_UNCERTAINTY_MS,
        "maximum_start_end_origin_drift_ms": CAPTURE_CLOCK_MAX_ORIGIN_DRIFT_MS,
        "start": None, "end": None,
    }
    try:
        before = time.monotonic_ns()
        value = page.evaluate(CAPTURE_CLOCK_READ)
        after = time.monotonic_ns()
        if (not isinstance(value, dict) or not isinstance(value.get("now"), (int, float))
                or not isinstance(value.get("started"), (int, float))
                or not math.isfinite(value["now"]) or not math.isfinite(value["started"])
                or value["now"] < value["started"] or before <= 0 or after < before):
            raise ValueError("invalid browser clock sample")
        midpoint = (before + after) // 2
        origin = round(midpoint - (value["now"] - value["started"]) * 1e6)
        bracket_ms = (after - before) / 1e6
        uncertainty_ms = math.ceil((bracket_ms / 2 + 1.0) * 1000) / 1000
        if origin <= 0 or not math.isfinite(uncertainty_ms):
            raise ValueError("invalid clock mapping")
        calibration[edge] = {
            "sampler_origin_monotonic_ns": origin,
            "monotonic_before_ns": before, "monotonic_after_ns": after,
            "browser_performance_now_ms": value["now"],
            "sampler_started_performance_ms": value["started"],
            "bracket_ms": round(bracket_ms, 3),
            "uncertainty_ms": uncertainty_ms,
        }
    except Exception:
        calibration[edge] = None
    start, end = calibration.get("start"), calibration.get("end")
    if start:
        calibration["sampler_origin_monotonic_ns"] = start["sampler_origin_monotonic_ns"]
    if not start or not end:
        calibration["status"] = "capture_clock_unknown" if edge == "end" else "awaiting_end_sample"
        return calibration
    drift_ms = abs(end["sampler_origin_monotonic_ns"]
                   - start["sampler_origin_monotonic_ns"]) / 1e6
    calibration["origin_drift_ms"] = round(drift_ms, 3)
    calibration["status"] = (
        "calibrated" if max(start["uncertainty_ms"], end["uncertainty_ms"])
        <= CAPTURE_CLOCK_MAX_ESTIMATED_UNCERTAINTY_MS
        and drift_ms <= CAPTURE_CLOCK_MAX_ORIGIN_DRIFT_MS else "capture_clock_unknown")
    return calibration


def collect(args):
    output_dir = args.output or ROOT / "logs" / "real-browser-acceptance"
    recording_path, report_path, score_path = _result_paths(output_dir, args.label)
    remote = args.media.startswith(("http://", "https://"))
    observe_recovery = bool(getattr(args, "observe_recovery", False))
    observe_completed_playback = bool(getattr(args, "observe_completed_playback", False))
    media_path = safe_remote_source(args.media) if remote else str(Path(args.media).resolve())
    started_at = None
    started = None
    events, errors, samples, checkpoints, page_errors = [], [], [], [], []
    diagnostics, websocket_errors, session_post_failures = [], [], []
    posts = {"count": 0, "started": None}
    max_session_posts = getattr(args, "max_session_posts", None)
    session_limits = {"allowed": 0, "rejected": 0}
    session_post_statuses = []
    delete_responses = []
    connection_generation = {"latest": 0}
    latest_retryable_error = {"generation": None, "at": None}
    stop_state = {"requested": False, "trigger": None, "delete_status": None}
    source_before = None
    if not remote:
        try:
            source_before = {"identity": file_identity(media_path), "sha256": sha256_file(media_path)}
        except OSError:
            errors.append({"type": "local_input_unavailable"})
    live_cap, video_eof = False, False
    checkpoint_post_delta = None
    browser = page = None
    sampler_started = False
    start_clicked = False
    sync_capture = bool(getattr(args, "capture_acoustic_sync", False))
    playback_evidence = bool(getattr(args, "capture_playback_evidence", False))
    readability_video = bool(getattr(args, "capture_readability_video", False))
    capture_enabled = sync_capture or playback_evidence
    acoustic_capture = ({"mode": "browser_web_audio_media_element", "audio": None,
                         "screenshots": [], "screenshot_transition_count": 0}
                        if capture_enabled else None)
    if playback_evidence:
        acoustic_capture.update({
            "purpose": "long_observation", "acceptance_assessed": False,
            "sync_gate_passed": None,
            "media_element_id": "player" if remote else "audioEl",
            "clock_calibration": None,
        })
    screenshot_state = {"value": ("", False), "index": 1}
    candidate_revision, candidate_dirty = (
        _candidate_identity() if capture_enabled or readability_video else (None, None))
    readability_video_path = (Path(output_dir).expanduser() / f"{args.label}.readability.webm"
                              if readability_video else None)
    readability_video_dir = (Path(output_dir).expanduser()
                             / f"{args.label}.readability-frames"
                             if readability_video else None)
    readability_capture = ({
        "status": "requested",
        "path": str(readability_video_path),
        "viewport": dict(CAPTURE_VIEWPORT),
        "candidate_revision": candidate_revision,
        "candidate_worktree_dirty": candidate_dirty,
        "clock_relation": {
            "status": "unknown",
            "video_pts_zero_confirmed": False,
            "reason": "video/DOM clock relation was not bracketed",
        },
    } if readability_video else None)
    video_clock = ({"page_context_created_monotonic_ns": None,
                    "dom_sampler_start_monotonic_ns": None}
                   if readability_capture is not None else None)
    next_progress_at = 0.0
    progress_path = Path(output_dir).expanduser() / f"{args.label}.progress.json"

    def capture_error(kind):
        if not any(error.get("type") == kind for error in errors):
            errors.append({"type": kind})

    def write_progress():
        nonlocal next_progress_at
        now = time.monotonic()
        if started is None or now < next_progress_at:
            return
        next_progress_at = now + 2
        latest = samples[-1] if samples else {}
        last_subtitle = next((event for event in reversed(events)
                              if event["type"] == "subtitle"), {})
        word_ends = [word[1] for word in last_subtitle.get("words") or []
                     if len(word) > 1 and isinstance(word[1], (int, float))]
        through = [last_subtitle["end"]] if isinstance(last_subtitle.get("end"), (int, float)) else []
        _write_json(progress_path, {
            "label": args.label, "running": True,
            "elapsed_seconds": round(now - started, 3),
            "session_post_start_count": posts["count"],
            "session_post_rejected_count": session_limits["rejected"],
            "sample_count": len(samples),
            "media_time": latest.get("media_time"),
            "paused": latest.get("paused"), "buffering": latest.get("buffering"),
            "caption_visible": latest.get("visible"),
            "latest_subtitle_observed_after_ms": last_subtitle.get("observed_after_ms"),
            "latest_subtitle_end": last_subtitle.get("end"),
            "latest_speech_through": max(through + word_ends, default=None),
            "error_count": len(errors) + len(page_errors) + len(websocket_errors),
        })

    def drain():
        nonlocal video_eof
        if page is not None and sampler_started:
            batch = drain_samples(page)
            samples.extend(batch)
            video_eof |= any(sample.get("ended") for sample in batch)
            if (acoustic_capture is not None and batch
                    and not any(error.get("type") == "pixel_capture_unavailable" for error in errors)):
                sample = batch[-1]
                visible = sample.get("visible") is True
                state = (sample.get("visible_text", "") if visible else "", visible)
                if state != screenshot_state["value"]:
                    acoustic_capture["screenshot_transition_count"] += 1
                    try:
                        screenshot = capture_visible_screenshot(
                            page, Path(output_dir).expanduser() / f"{args.label}.screens",
                            Path(output_dir).expanduser().resolve(), screenshot_state["index"],
                        )
                        if screenshot and (screenshot["visible_text"], screenshot["visible"]) == state:
                            screenshot["transition_observed_after_ms"] = sample.get(
                                "observed_after_ms")
                            acoustic_capture["screenshots"].append(_safe_value(screenshot))
                            screenshot_state["index"] += 1
                            screenshot_state["value"] = state
                    except Exception:
                        capture_error("pixel_capture_unavailable")

    def on_frame(payload, generation=None):
        if isinstance(payload, bytes):
            try:
                payload = payload.decode("utf-8")
            except UnicodeDecodeError:
                return
        try:
            raw = json.loads(payload)
        except (TypeError, json.JSONDecodeError):
            return
        event = sanitize_ws_event(raw, (time.monotonic() - started) * 1000)
        if event:
            if observe_recovery and generation is not None:
                event["connection_generation"] = generation
                if event["type"] in ("subtitle", "caption_remove", "preview"):
                    original_id = _safe_sentence_identifier(event.get("sentence_id"))
                    if original_id is not None:
                        event["provider_sentence_id"] = original_id
                        event["sentence_id"] = f"generation-{generation}:{original_id}"
                    elif event.get("sentence_id") is not None:
                        # Invalid compound IDs cannot safely identify a scorer cue.
                        event.pop("sentence_id", None)
            events.append(event)
            if event["type"] == "error":
                error = {"type": "recognition_error",
                         "failure_category": event.get("failure_category"),
                         "retryable": event.get("retryable")}
                for name in SDK_FAILURE_VALUES:
                    if name in event:
                        error[name] = event[name]
                if event.get("connection_generation") is not None:
                    error["connection_generation"] = event["connection_generation"]
                errors.append(error)
                if observe_recovery and event.get("retryable") is True:
                    latest_retryable_error.update(generation=generation, at=time.monotonic())

    def count_session_post(route):
        if route.request.method.upper() == "POST":
            if max_session_posts is not None and posts["count"] >= max_session_posts:
                session_limits["rejected"] += 1
                if not any(error.get("type") == "session_post_limit_exceeded"
                           for error in errors):
                    errors.append({"type": "session_post_limit_exceeded",
                                   "limit": max_session_posts})
                # Refuse before the request reaches the recognition provider.
                route.abort()
                return
            posts["count"] += 1
            session_limits["allowed"] += 1
            posts["started"] = posts["started"] or time.monotonic()
        route.continue_()

    def observe_response(response):
        request = response.request
        path = urlsplit(response.url).path
        diagnostic, failure = classify_http_response(request.method, path, response.status)
        if diagnostic:
            diagnostics.append(diagnostic)
        if failure:
            session_post_failures.append(failure)
        if request.method.upper() == "POST" and path == "/api/cloud/sessions":
            session_post_statuses.append(response.status)
        elif request.method.upper() == "DELETE" and re.fullmatch(
                r"/api/cloud/sessions/[^/]+", path):
            # Record only the status; the request URL contains the opaque capability.
            delete_responses.append(int(response.status))

    def on_request_failed(request):
        path = urlsplit(request.url).path
        category = _endpoint_category(request.method, path)
        if category != "other":
            diagnostics.append({"type": "request_failed", "endpoint_category": category})
        if request.method.upper() == "POST" and path == "/api/cloud/sessions":
            session_post_failures.append({"type": "session_start_request_failed"})

    def on_socket_error(message, generation=None):
        error = classify_runtime_error("websocket", message)[1]
        if generation is not None:
            error["connection_generation"] = generation
        websocket_errors.append(error)

    def on_websocket(socket):
        if observe_recovery:
            try:
                if urlsplit(socket.url).path != "/ws":
                    return
            except (AttributeError, TypeError, ValueError):
                websocket_errors.append({"type": "websocket_transport_error"})
                return
            connection_generation["latest"] += 1
            generation = connection_generation["latest"]
            socket.on("framereceived", lambda payload, generation=generation:
                      on_frame(payload, generation))
            socket.on("socketerror", lambda message, generation=generation:
                      on_socket_error(message, generation))
            return
        socket.on("framereceived", on_frame)
        socket.on("socketerror", on_socket_error)

    def latest_end_event():
        if not observe_recovery:
            return next((event for event in reversed(events) if event["type"] == "end"), None)
        generation = connection_generation["latest"]
        return next((event for event in reversed(events)
                     if event["type"] == "end"
                     and event.get("connection_generation") == generation), None)

    def has_retryable_error(generation):
        return any(event.get("type") == "error"
                   and event.get("connection_generation") == generation
                   and event.get("retryable") is True for event in events)

    def on_console(message):
        if message.type == "error":
            diagnostics.append(classify_runtime_error("console", message.text)[1])

    def on_page_error(error):
        page_errors.append(classify_runtime_error("page", str(error))[1])

    def stop_active(trigger):
        if page is None:
            return False
        try:
            active = page.locator("#stop").is_visible()
            response_count_before = len(delete_responses)
            stop_if_active(page)
        except Exception as exc:
            errors.append({"type": "cleanup_stop_error", "message": sanitize_text(str(exc))})
            return False
        if not active:
            return False
        stop_state["requested"] = True
        stop_state["action"] = "operator_cancelled"
        stop_state["trigger"] = trigger
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and len(delete_responses) <= response_count_before:
            try:
                page.wait_for_timeout(100)
            except Exception:
                break
        if len(delete_responses) > response_count_before:
            stop_state["delete_status"] = delete_responses[-1]
        return True

    def capture_readability_video():
        video = page.video if page is not None else None
        if video is None:
            readability_capture.update({"status": "failed",
                                        "reason": "page has no video recorder"})
            capture_error("readability_video_unavailable")
            return
        try:
            # The saved WebM is finalized only after this page's context closes.
            page.context.close()
            video.save_as(str(readability_video_path))
            if (not readability_video_path.is_file()
                    or readability_video_path.stat().st_size <= 0):
                raise RuntimeError("saved readability video is missing or empty")
            readability_capture.update({
                "status": "captured",
                "size_bytes": readability_video_path.stat().st_size,
                "sha256": sha256_file(readability_video_path),
            })
        except Exception as exc:
            readability_capture.update({"status": "failed",
                                        "reason": sanitize_text(str(exc))})
            capture_error("readability_video_unavailable")

    def close_browser():
        if page is not None:
            if not stop_state["requested"]:
                stop_active("collector_cleanup")
            # WebSocket is expected to close before DELETE returns. Drain available public
            # events without treating the absence of an end event as a cleanup failure.
            drain()
            if playback_evidence:
                acoustic_capture["clock_calibration"] = _calibrate_capture_clock(
                    page, acoustic_capture.get("clock_calibration"), "end")
                if acoustic_capture["clock_calibration"].get("status") != "calibrated":
                    capture_error("playback_capture_clock_unknown")
            try:
                page.evaluate("() => window.__realAcceptanceSampler?.stop()")
                drain()
            except Exception:
                pass
            if acoustic_capture is not None and start_clicked:
                try:
                    acoustic_capture["audio"] = save_audio_capture(
                        page, Path(output_dir).expanduser() / f"{args.label}.playback.webm",
                        Path(output_dir).expanduser().resolve(),
                    )
                    if acoustic_capture["audio"].get("status") != "captured":
                        capture_error("playback_audio_capture_unavailable")
                    elif playback_evidence:
                        audio = acoustic_capture["audio"]
                        volume = audio.get("media_element_volume")
                        volume_valid = (isinstance(volume, (int, float))
                                        and not isinstance(volume, bool) and volume > 0)
                        if (audio.get("media_element_id") != acoustic_capture["media_element_id"]
                                or audio.get("signal_observed") is not True
                                or audio.get("media_element_muted") is not False
                                or not volume_valid):
                            capture_error("playback_audio_capture_unavailable")
                except Exception:
                    acoustic_capture["audio"] = {"status": "capture_failed"}
                    capture_error("playback_audio_capture_unavailable")
            if readability_capture is not None:
                capture_readability_video()
        if browser is not None:
            browser.close()

    if readability_capture is not None and readability_video_path.exists():
        # Refuse before the browser or any recognition session starts; keep the old file.
        readability_capture.update({
            "status": "failed",
            "reason": "readability video target already exists; refusing to overwrite",
        })
        errors.append({"type": "readability_video_target_exists"})

    try:
        if not errors:
            with sync_playwright() as playwright:
                try:
                    browser = launch_browser(playwright)
                    page_options = {"viewport": dict(CAPTURE_VIEWPORT)}
                    if readability_capture is not None:
                        readability_video_dir.mkdir(parents=True, exist_ok=True)
                        page_options.update({
                            "record_video_dir": str(readability_video_dir),
                            "record_video_size": dict(CAPTURE_VIEWPORT),
                        })
                    video_create_before = (time.monotonic_ns()
                                           if readability_capture is not None else None)
                    page = browser.new_page(**page_options)
                    if readability_capture is not None:
                        video_clock["page_context_created_monotonic_ns"] = [
                            video_create_before, time.monotonic_ns()]
                    page.set_default_timeout(10_000)
                    page.route("**/api/cloud/sessions", count_session_post)
                    page.on("response", observe_response)
                    page.on("requestfailed", on_request_failed)
                    page.on("pageerror", on_page_error)
                    page.on("console", on_console)
                    page.on("websocket", on_websocket)
                    page.goto(BASE, wait_until="domcontentloaded", timeout=20_000)
                    page.locator("#url").fill(args.media)
                    started_at = datetime.now(timezone.utc).isoformat()
                    started = time.monotonic()
                    video_sampler_before = (time.monotonic_ns()
                                            if readability_capture is not None else None)
                    page.evaluate(SAMPLER_START)
                    sampler_started = True
                    if readability_capture is not None:
                        sampler_bracket = [video_sampler_before, time.monotonic_ns()]
                        created_bracket = video_clock["page_context_created_monotonic_ns"]
                        video_clock["dom_sampler_start_monotonic_ns"] = sampler_bracket
                        readability_capture["clock_relation"] = {
                            "status": "unknown",
                            "video_pts_zero_confirmed": False,
                            "reason": "WebM PTS zero is set inside page creation and shares "
                                      "no clock with the DOM sampler",
                            "page_context_created_monotonic_ns": created_bracket,
                            "dom_sampler_start_monotonic_ns": sampler_bracket,
                            "dom_sampler_start_after_context_creation_ms": {
                                "min": round((sampler_bracket[0] - created_bracket[1]) / 1e6, 3),
                                "max": round((sampler_bracket[1] - created_bracket[0]) / 1e6, 3),
                            },
                        }
                    if playback_evidence:
                        acoustic_capture["clock_calibration"] = _calibrate_capture_clock(
                            page, None, "start")
                        clock_start = acoustic_capture["clock_calibration"].get("start")
                        if (not clock_start or clock_start["uncertainty_ms"]
                                > CAPTURE_CLOCK_MAX_ESTIMATED_UNCERTAINTY_MS):
                            capture_error("playback_capture_clock_unknown")
                    if acoustic_capture is not None:
                        target_id = acoustic_capture.get("media_element_id") or "audioEl"
                        acoustic_capture["installation"] = _safe_value(
                            install_audio_capture(page, media_element_id=target_id))
                        installation = acoustic_capture["installation"]
                        if (installation.get("status") == "installed"
                                and installation.get("output_clock_supported") is not True):
                            capture_error("playback_capture_clock_unknown")
                        if (installation.get("status") != "installed"
                                or (playback_evidence and (
                                    installation.get("media_element_id") != target_id
                                    or not isinstance(installation.get("media_element_volume"),
                                                      (int, float))
                                    or installation["media_element_volume"] <= 0))):
                            capture_error("playback_audio_capture_unavailable")
                    preflight_ok = not errors
                    if preflight_ok:
                        page.locator("#start").click()
                        start_clicked = True

                    # Remote HLS first awaits /channels, whose proxy request timeout is 20s.
                    no_start_deadline = started + 15 + (20 if _is_remote_hls_source(args.media) else 0)
                    while preflight_ok:
                        drain()
                        write_progress()
                        if session_limits["rejected"]:
                            break
                        if acoustic_capture is not None:
                            capture_status = page.evaluate("() => window.__acousticCapture?.status()")
                            if capture_status == "clock_error":
                                capture_error("playback_capture_clock_unknown")
                            elif capture_status not in ("installed", "recording"):
                                capture_error("playback_audio_capture_unavailable")
                        if any(error.get("type") in (
                                "pixel_capture_unavailable", "playback_audio_capture_unavailable",
                                "playback_capture_clock_unknown") for error in errors):
                            stop_active("capture_failure")
                            break
                        if args.stop_file and args.stop_file.exists():
                            stop_active("operator_signal")
                            break
                        end = latest_end_event()
                        player_failure = next((fatal_player_sample(sample)
                                               for sample in reversed(samples[-5:])
                                               if fatal_player_sample(sample)), None)
                        if player_failure:
                            errors.append(player_failure)
                        event_errors = [event for event in events if event["type"] == "error"]
                        nonretryable_error = any(event.get("retryable") is not True
                                                 for event in event_errors)
                        fatal_event_error = bool(event_errors) and (
                            not observe_recovery or nonretryable_error)
                        latest_sample = samples[-1] if samples else {}
                        retry_ui_exhausted = (
                            observe_recovery
                            and latest_sample.get("retry_visible") is True
                            and latest_sample.get("status_is_error") is True
                        )
                        # The live UI exposes exhausted recovery as a persistent manual-retry
                        # button, not an error-class status. Its automatic backoff tops out at 2s.
                        retry_ui_exhausted |= (
                            observe_recovery
                            and latest_sample.get("retry_visible") is True
                            and latest_retryable_error["generation"] == connection_generation["latest"]
                            and latest_retryable_error["at"] is not None
                            and time.monotonic() - latest_retryable_error["at"]
                            >= RECOVERY_BACKOFF_GRACE_SECONDS
                        )
                        ui_recovery_exhausted = (
                            latest_sample.get("retry_visible") is True
                            and latest_sample.get("stop_visible") is False
                        )
                        if ui_recovery_exhausted:
                            errors.append({"type": "ui_recovery_exhausted"})
                        if (page_errors or websocket_errors or player_failure
                                or session_post_failures or fatal_event_error
                                or retry_ui_exhausted or ui_recovery_exhausted):
                            errors.extend(session_post_failures)
                            break
                        if not posts["count"]:
                            if time.monotonic() >= no_start_deadline or any(
                                    s.get("status_is_error") for s in samples[-5:]):
                                errors.append({"type": "session_start_missing"})
                                break
                        elif not session_post_statuses:
                            if time.monotonic() - posts["started"] >= 15:
                                errors.append({"type": "session_start_response_missing"})
                                break
                        elif not 200 <= session_post_statuses[-1] < 300:
                            errors.append({"type": "session_start_http_error",
                                           "status": session_post_statuses[-1]})
                            break
                        elif remote:
                            if time.monotonic() - posts["started"] >= args.seconds:
                                live_cap = True
                                stop_active("observation_cap")
                                break
                            if end:
                                drain_completed = (observe_completed_playback
                                                   and end.get("reason") == "completed" and not video_eof)
                                if not drain_completed and not (observe_recovery
                                        and end.get("reason") in ("error", "failed")
                                        and has_retryable_error(connection_generation["latest"])):
                                    break
                        elif end:
                            if end.get("reason") != "completed" or video_eof:
                                break
                        if not remote and time.monotonic() - started >= args.timeout:
                            errors.append({"type": "local_timeout"})
                            break
                        if (remote and posts["started"] is not None
                                and time.monotonic() - posts["started"] >= args.seconds + 15):
                            errors.append({"type": "live_start_timeout"})
                            break
                        page.wait_for_timeout(50 if acoustic_capture is not None else 200)

                    drain()
                    last_end = latest_end_event()
                    last_reason = last_end.get("reason") if last_end else None
                    if not remote and last_reason == "completed" and video_eof and not errors and not page_errors:
                        before = posts["count"]
                        checkpoint_dir = Path(output_dir).expanduser() / args.label
                        if args.checkpoints:
                            checkpoint_dir.mkdir(parents=True, exist_ok=True)
                        for point in args.checkpoints:
                            screenshot_path = checkpoint_dir / f"{point:g}s.png"
                            before_point = posts["count"]
                            checkpoint = _take_checkpoint(page, point, started, screenshot_path)
                            checkpoint["session_post_start_count_before"] = before_point
                            checkpoint["session_post_start_count_after"] = posts["count"]
                            checkpoint["session_post_delta"] = posts["count"] - before_point
                            checkpoints.append(checkpoint)
                        checkpoint_post_delta = posts["count"] - before
                        if checkpoint_post_delta:
                            errors.append({"type": "recognition_post_after_completed_seek",
                                           "count": checkpoint_post_delta})
                finally:
                    # Stop and drain while Playwright's event loop is still alive.
                    close_browser()
    except Exception as exc:
        errors.append({"type": "collector_error", "message": sanitize_text(str(exc))})
    if readability_capture is not None and readability_capture.get("status") == "requested":
        readability_capture.update({"status": "failed",
                                    "reason": "video capture did not complete"})
        capture_error("readability_video_unavailable")
    if (playback_evidence
            and (acoustic_capture.get("clock_calibration") or {}).get("status") != "calibrated"):
        capture_error("playback_capture_clock_unknown")
    if started is None:
        started_at, started = datetime.now(timezone.utc).isoformat(), time.monotonic()
    errors.extend(page_errors)
    errors.extend(websocket_errors)
    terminal_reasons = [e.get("reason") for e in events if e.get("type") == "end"]
    last_end = latest_end_event()
    last_reason = last_end.get("reason") if last_end else None
    terminal_error = last_reason in ("error", "failed")
    if terminal_error and not any(error.get("type") == "terminal_error" for error in errors):
        errors.append({"type": "terminal_error"})
    hard_error = bool(errors)
    if (stop_state["requested"]
            and stop_state["trigger"] in ("observation_cap", "operator_signal")
            and stop_state["delete_status"] == 200 and posts["count"]
            and not terminal_error and not hard_error):
        status, signal, reason = "cancelled", "cancelled", "cancelled"
    elif last_reason == "completed" and (remote or video_eof) and not hard_error:
        status, signal, reason = "completed", "end", "completed"
    else:
        status = "failed"
        signal = "end" if last_reason else ("cancelled" if live_cap else None)
        reason = last_reason or ("cancelled" if live_cap else "completion_unverified")
        if not remote and (last_reason != "completed" or not video_eof) and not hard_error:
            errors.append({"type": "local_eof_or_normal_end_missing"})
        if remote and live_cap and stop_state["delete_status"] != 200 and not hard_error:
            errors.append({"type": "live_stop_delete_unconfirmed"})
        if remote and not live_cap and last_reason not in (None, "completed") and not hard_error:
            errors.append({"type": "unexpected_remote_terminal_reason"})

    gaps = [b["observed_after_ms"] - a["observed_after_ms"] for a, b in zip(samples, samples[1:])]
    max_gap = max(gaps, default=0)
    measurement_invalid = len(samples) < 2 or max_gap > 100 or any(
        item.get("within_sampling_tolerance") is False for item in checkpoints)
    metadata = {"language": args.language, "media_kind": "remote_stream" if remote else "local_file",
                "sample_interval_ms": 50, "sampling_tolerance_seconds": 0.1,
                "session_post_start_count": posts["count"],
                "session_post_rejected_count": session_limits["rejected"],
                "max_session_posts": max_session_posts,
                "video_eof_observed": video_eof,
                "live_seconds_cap_reached": live_cap,
                "observe_completed_playback": observe_completed_playback,
                "operator_stop": stop_state.copy()}
    if observe_recovery:
        metadata["observe_recovery"] = True
    metadata["session_delete_statuses"] = delete_responses.copy()
    recording = write_browser_recording(media_path, recording_path, events, status, signal, reason,
                                        errors, started_at, started, metadata, source_before)
    errors = recording.get("errors", errors)
    if readability_capture is not None:
        readability_capture["input"] = {
            "source_kind": recording.get("source_kind"),
            "value": recording.get("input"),
            "sha256": recording.get("input_sha256"),
            "identity_before": recording.get("input_identity_before"),
            "identity_after": recording.get("input_identity_after"),
            "unchanged": recording.get("input_unchanged"),
        }
    metrics = build_metric_evidence(
        browser_observed=sampler_started,
        sampling_valid=not measurement_invalid,
        remote=remote,
        samples=samples,
        checkpoints=checkpoints,
        checkpoints_requested=bool(args.checkpoints),
        session_post_start_count=posts["count"],
        operator_stop=stop_state,
        recording=recording,
        acoustic_sync_assessed=False,
        checkpoint_post_delta=checkpoint_post_delta,
    )
    score_result = None
    if args.reference and args.language and recording["recording_status"] == "completed":
        try:
            manifest = json.loads(Path(args.reference).read_text(encoding="utf-8"))
            score_result = _write_json(score_path, score(manifest, recording, args.language))
            recording["real_accuracy_tested"] = True
            _write_json(recording_path, recording)
        except Exception as exc:
            errors.append({"type": "scoring_error", "message": sanitize_text(str(exc))})
            recording["real_accuracy_tested"] = False
            recording["errors"] = _safe_value(errors)
            _write_json(recording_path, recording)

    actual_captions = [s for s in samples if s.get("visible")]
    first_caption = actual_captions[0] if actual_captions else None
    first_ready = next((e for e in events if e.get("type") == "ready"), None)
    first_playing = next((s for s in samples if not s.get("paused") and (s.get("media_time") or 0) > 0), None)
    overflow = [s for s in actual_captions if s.get("line_count", 0) > 2.1
                or s.get("clipped") or s.get("height_clipped")]
    report = {
        "label": args.label, "media_kind": metadata["media_kind"],
        "recording_status": recording["recording_status"],
        "completion_signal": recording.get("completion_signal"),
        "completion_reason": recording.get("completion_reason"),
        "terminal_reasons": terminal_reasons,
        "simulated_recognition": False,
        "real_accuracy_tested": recording["real_accuracy_tested"],
        "acoustic_sync_assessed": False, "user_audio_heard": False,
        "human_reference_reviewed": False,
        "source_verified": score_result.get("source_verified") if score_result else None,
        "source_verified_from": "score_original_acceptance.score" if score_result else None,
        "score_path": str(score_path) if score_result else None,
        "session_post_start_count": posts["count"],
        "session_post_rejected_count": session_limits["rejected"],
        "max_session_posts": max_session_posts,
        "operator_stop": stop_state.copy(),
        "session_delete_statuses": delete_responses.copy(),
        "session_post_starts_during_completed_seek": checkpoint_post_delta,
        "video_eof_observed": video_eof, "live_seconds_cap_reached": live_cap,
        "observe_completed_playback": observe_completed_playback,
        "sampling": {"requested_interval_ms": 50, "tolerance_ms": 100,
                     "sample_count": len(samples), "max_observed_gap_ms": round(max_gap, 1),
                     "status": "measurement_invalid" if measurement_invalid else "valid"},
        "metrics": metrics,
        "sampling_continuity": analyze_sampling_continuity(samples),
        "preparation": {
            "first_ready_after_ms": first_ready.get("observed_after_ms") if first_ready else None,
            "first_playing_after_ms": first_playing.get("observed_after_ms") if first_playing else None,
            "first_visible_caption": ({"after_ms": first_caption["observed_after_ms"],
                                       "media_time": first_caption["media_time"],
                                       "text": first_caption["visible_text"]} if first_caption else None),
        },
        "timeline_samples": samples, "visible_caption_overflow_samples": overflow,
        "checkpoints": checkpoints, "errors": errors, "diagnostics": diagnostics,
        "recording_path": str(recording_path),
    }
    if acoustic_capture is not None:
        if sync_capture:
            report["language"] = args.language
            report["candidate_revision"] = candidate_revision
            report["candidate_worktree_dirty"] = candidate_dirty
            report["acoustic_capture"] = _safe_value(acoustic_capture)
            report["acoustic_capture"]["physical_output_latency"] = "unknown"
        else:
            report["playback_evidence"] = _safe_value(acoustic_capture)
            report["playback_evidence"]["physical_output_latency"] = "unknown"
            report["playback_evidence"]["candidate_revision"] = candidate_revision
            report["playback_evidence"]["candidate_worktree_dirty"] = candidate_dirty
    if readability_capture is not None:
        report["readability_video"] = _safe_value(readability_capture)
        report["readability_video"]["actual_fps_verified"] = False
        report["readability_video"]["playwright_default_fps"] = READABILITY_VIDEO_FPS
    _write_json(report_path, report)
    _write_json(progress_path, {
        "label": args.label, "running": False,
        "recording_status": recording["recording_status"],
        "live_seconds_cap_reached": live_cap,
        "operator_stop_trigger": stop_state.get("trigger"),
        "report_path": str(report_path),
    })
    success = (recording["recording_status"] == "completed"
               or (remote and live_cap and recording["recording_status"] == "cancelled"))
    return {"label": args.label, "recording_status": recording["recording_status"],
            "session_post_start_count": posts["count"], "timeline_sample_count": len(samples),
            "simulated_recognition": False, "real_accuracy_tested": recording["real_accuracy_tested"],
            "measurement_status": "measurement_invalid" if measurement_invalid else "valid",
            "exit_ok": success and not errors and not measurement_invalid,
            "recording_path": str(recording_path), "report_path": str(report_path)}


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--media", required=True, help="Local media path or HTTP(S) stream URL")
    parser.add_argument("--label", required=True, help="Short artifact label")
    parser.add_argument("--output", type=Path, default=None, help="Artifact output directory")
    parser.add_argument("--seconds", type=float, default=300,
                        help="Maximum observation seconds for HTTP(S) sources")
    parser.add_argument("--observe-recovery", action="store_true",
                        help="Keep sampling retryable live recognition recovery; errors still fail the run")
    parser.add_argument("--observe-completed-playback", action="store_true",
                        help="Keep remote playback sampling after recognition completes, until media EOF or --seconds")
    parser.add_argument("--timeout", type=float, default=420,
                        help="Maximum wall seconds for local-file recognition and playback")
    parser.add_argument("--reference", type=Path, help="Optional fixed reference manifest")
    parser.add_argument("--language", choices=("zh", "en"), help="Language for optional scoring")
    capture_group = parser.add_mutually_exclusive_group()
    capture_group.add_argument("--capture-acoustic-sync", action="store_true",
                               help="Capture fixed-reference browser audio and caption pixels")
    capture_group.add_argument("--capture-playback-evidence", action="store_true",
                               help="Capture unscored long-playback audio/pixels; clock requires <=50 ms estimated uncertainty and start/end drift")
    parser.add_argument("--capture-readability-video", action="store_true",
                        help="Record the actual 1280x800 page viewport as WebM for later readability review")
    parser.add_argument("--checkpoints", type=parse_checkpoints, default=[],
                        help="Optional comma-separated local seek checkpoints, such as 5.1,23.8")
    parser.add_argument("--max-session-posts", type=int, default=None,
                        help="Refuse recognition session POSTs after this positive count; default unlimited")
    parser.add_argument("--stop-file", type=Path,
                        help="Cancel only this observation if the file appears; preserve its report")
    args = parser.parse_args(argv)
    if args.stop_file and args.stop_file.exists():
        parser.error("--stop-file already exists; no observation was started")
    if args.observe_recovery and not args.media.startswith(("http://", "https://")):
        parser.error("--observe-recovery is supported only for HTTP(S) sources")
    if args.observe_completed_playback and not args.media.startswith(("http://", "https://")):
        parser.error("--observe-completed-playback is supported only for HTTP(S) sources")
    if not args.media.startswith(("http://", "https://")):
        windows_drive_path = re.match(r"^[A-Za-z]:[\\/]", args.media)
        if (args.capture_playback_evidence and not windows_drive_path
                and re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", args.media)):
            parser.error("--capture-playback-evidence accepts local files or direct HTTP(S) HLS only")
        args.media = str(Path(args.media).expanduser().resolve())
    if not math.isfinite(args.seconds) or args.seconds <= 0:
        parser.error("--seconds must be a finite positive duration")
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout must be a finite positive duration")
    if args.max_session_posts is not None and args.max_session_posts <= 0:
        parser.error("--max-session-posts must be a positive integer")
    if args.reference and not args.language:
        parser.error("--language is required with --reference")
    if args.capture_acoustic_sync and args.media.startswith(("http://", "https://")):
        parser.error("--capture-acoustic-sync requires a local file matching the fixed reference")
    if args.capture_acoustic_sync and (not args.reference or not args.language):
        parser.error("--capture-acoustic-sync requires --reference and --language")
    if args.capture_playback_evidence:
        if args.reference or args.language:
            parser.error("--capture-playback-evidence does not accept --reference or --language")
        if args.media.startswith(("http://", "https://")) and not _is_remote_hls_source(args.media):
            parser.error("--capture-playback-evidence accepts remote HTTP(S) .m3u8 sources only")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", args.label):
        parser.error("--label must contain 1-80 letters, numbers, dots, underscores, or hyphens")
    return args


def main(argv=None):
    args = parse_args(argv)
    result = collect(args)
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return 0 if result["exit_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
