"""Observe local pause/seek ownership through the real player and HTTP API."""
import hashlib
import json
from pathlib import Path
import subprocess
import time

from playwright.sync_api import sync_playwright

from e2e_original_release import (
    ROOT, launch_browser, open_scenario, request, snapshot, stop_if_active, wait_complete,
)


def file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def candidate_identity():
    """Identify the uncommitted candidate the browser exercised."""
    head = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
    diff = subprocess.check_output(["git", "-C", str(ROOT), "diff", "HEAD"])
    return {"head": head, "worktree_diff_sha256": hashlib.sha256(diff).hexdigest()}


def evidence(page, session_posts, **extra):
    """One control observation from public state only (fixture counters + DOM)."""
    view = snapshot(page)
    state = request("/__fixture/state")
    item = {"media_position": round(view["time"], 3), "post_count": len(session_posts),
            "started": state["started"], "active": state["active"],
            "audio_seconds": round(state["audio_seconds"], 2),
            "status": view["status"], "caption_visible": bool(view["text"])}
    item.update(extra)
    return item


def hold(page, seconds):
    page.locator("video").evaluate("video=>video.pause()")
    page.wait_for_timeout(300)  # Allow the in-flight pause control to arrive.
    before = snapshot(page)
    counter = request("/__fixture/state")
    page.wait_for_timeout(seconds * 1000)
    after = snapshot(page)
    following = request("/__fixture/state")
    assert abs(after["time"] - before["time"]) < .05, (before, after)
    assert following["started"] == counter["started"]
    assert following["audio_seconds"] - counter["audio_seconds"] < .15
    return {"before": before, "after": after, "state_before": counter, "state_after": following}


def wait_engine_closed(page, engine_id, timeout=5):
    """A short test wait: acceptance requires the old recognizer to close."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        engines = request("/__fixture/state")["lisca.engines"]
        match = next((item for item in engines if item["id"] == engine_id), None)
        if match is not None and match["closed"]:
            return round((time.monotonic() - (deadline - timeout)) * 1000)
        page.wait_for_timeout(50)
    raise AssertionError(f"old recognizer {engine_id} did not close")


def main():
    fixture = request("/__fixture/state")
    assert fixture.get("simulated_recognition") is True, "Offline fixture required"
    directory = ROOT / "logs" / "original-release-browser"
    directory.mkdir(parents=True, exist_ok=True)
    results, dialogs, session_posts = [], [], []
    decision = {"accept": False}
    with sync_playwright() as playwright:
        browser = launch_browser(playwright)
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        def handle_dialog(dialog):
            dialogs.append(dialog.message)
            if decision["accept"]:
                dialog.accept()
            else:
                dialog.dismiss()

        def handle_request(outgoing):
            # Count requests as they are sent, before any response arrives.
            if outgoing.method == "POST" and outgoing.url.endswith("/api/cloud/sessions"):
                data = outgoing.post_data_json or {}
                session_posts.append({"start_at": data.get("start_at"),
                                      "mode": data.get("mode"),
                                      "at_unix_seconds": time.time()})

        page.on("dialog", handle_dialog)
        page.on("request", handle_request)
        try:
            open_scenario(page, "normal", fixture["media"]["normal"])
            wait_complete(page)
            count = request("/__fixture/state")["started"]
            for seconds in (3, 30):
                posts_before = len(session_posts)
                held = hold(page, seconds)
                page.locator("video").evaluate("video=>{video.currentTime=2.4;video.play()}")
                page.wait_for_function("document.querySelector('video').currentTime>2.6")
                state = request("/__fixture/state")
                assert state["started"] == count
                assert len(session_posts) == posts_before, session_posts
                results.append(evidence(page, session_posts, case=f"completed-pause-{seconds}s",
                                        passed=True, snapshot=held["after"],
                                        new_recognition_requests=len(session_posts) - posts_before,
                                        active=state["active"]))
            page.locator("video").evaluate("video=>{video.currentTime=video.duration-.1;video.play()}")
            page.wait_for_function("document.querySelector('video').ended")
            assert not snapshot(page)["text"]
            page.locator("video").evaluate("video=>video.currentTime=.5")
            page.wait_for_function("document.querySelector('#current').innerText.includes('第一句')")
            assert request("/__fixture/state")["started"] == count
            results.append(evidence(page, session_posts, case="eof-clear-and-cached-revisit", passed=True))

            open_scenario(page, "controls", fixture["media"]["controls"])
            page.wait_for_function("""() => document.querySelector('video').currentTime>.3 &&
                document.querySelector('#current').innerText.includes('Prepared sentence 1')""",
                timeout=15000)
            state_before_pause = request("/__fixture/state")
            engine_before_pause = state_before_pause["lisca.engines"][-1]
            count = state_before_pause["started"]
            posts_before_pause = len(session_posts)
            processing = evidence(page, session_posts)
            assert processing["active"] == 1, processing
            assert processing["started"] == count, processing
            assert "已生成" not in processing["status"], processing
            assert not page.locator("video").evaluate("video=>video.ended")
            assert page.locator("video").evaluate("video=>video.duration") > 35
            held = hold(page, 3)
            after_pause = evidence(page, session_posts)
            assert after_pause["active"] == 1 and after_pause["started"] == count, after_pause
            assert after_pause["post_count"] == posts_before_pause, session_posts
            assert "已生成" not in held["before"]["status"], held["before"]
            results.append({**processing, "passed": True,
                            "case": "processing-pause-without-progress",
                            "status_before_pause": held["before"]["status"],
                            "posts_before_pause": posts_before_pause,
                            "posts_after_pause": after_pause["post_count"],
                            "post_delta_after_pause": after_pause["post_count"] - posts_before_pause,
                            "started_before_pause": count,
                            "started_after_pause": after_pause["started"],
                            "audio_seconds_before": processing["audio_seconds"],
                            "audio_seconds_after": after_pause["audio_seconds"],
                            "new_recognition_requests": after_pause["post_count"] - posts_before_pause,
                            "active_after": after_pause["active"]})

            # A short user pause is still inside the same live recognition session:
            # really resume playback and observe the media, the same engine, and the
            # request/start counters instead of inferring reuse from the pause alone.
            resume_from = after_pause["media_position"]
            page.locator("video").evaluate("video=>video.play()")
            page.wait_for_function("time=>document.querySelector('video').currentTime>time+.45",
                                   arg=resume_from, timeout=15000)
            resumed_view = snapshot(page)
            after_resume = evidence(page, session_posts)
            state_after_resume = request("/__fixture/state")
            engine_after_resume = state_after_resume["lisca.engines"][-1]
            assert after_resume["post_count"] == posts_before_pause, session_posts
            assert after_resume["started"] == count, after_resume
            assert after_resume["active"] == 1, after_resume
            assert after_resume["media_position"] > resume_from + .4, (after_pause, after_resume)
            assert "Prepared sentence 1" in resumed_view["text"], resumed_view
            assert engine_after_resume["id"] == engine_before_pause["id"], (
                engine_before_pause, engine_after_resume)
            assert engine_after_resume["closed"] is False, engine_after_resume
            feeds_before = engine_before_pause["feed_observations"]
            feeds_after = engine_after_resume["feed_observations"]
            assert feeds_before and feeds_after, (feeds_before, feeds_after)
            assert feeds_after[-1]["through"] > feeds_before[-1]["through"], (feeds_before, feeds_after)
            results.append({
                "case": "short-pause-resume-reuses-recognition", "passed": True,
                "pause_seconds": 3,
                "media_position_before_pause": processing["media_position"],
                "media_position_after_pause": resume_from,
                "media_position_after_resume": after_resume["media_position"],
                "media_delta_after_resume": round(after_resume["media_position"] - resume_from, 3),
                "session_posts_before_pause": posts_before_pause,
                "session_posts_after_pause": after_pause["post_count"],
                "session_posts_after_resume": after_resume["post_count"],
                "post_delta_after_pause": after_pause["post_count"] - posts_before_pause,
                "post_delta_after_resume": after_resume["post_count"] - after_pause["post_count"],
                "started_before_pause": count,
                "started_after_pause": after_pause["started"],
                "started_after_resume": after_resume["started"],
                "started_delta_after_resume": after_resume["started"] - after_pause["started"],
                "active_after_resume": after_resume["active"],
                "engine_id_before_pause": engine_before_pause["id"],
                "engine_id_after_resume": engine_after_resume["id"],
                "same_engine_active": (engine_after_resume["id"] == engine_before_pause["id"]
                                       and after_resume["active"] == 1),
                "engine_closed_after_resume": engine_after_resume["closed"],
                "feed_observations_before_pause": len(feeds_before),
                "feed_observations_after_resume": len(feeds_after),
                "feed_through_before_pause": round(feeds_before[-1]["through"], 3),
                "feed_through_after_resume": round(feeds_after[-1]["through"], 3),
                "audio_seconds_before_pause": processing["audio_seconds"],
                "audio_seconds_after_pause": after_pause["audio_seconds"],
                "audio_seconds_after_resume": after_resume["audio_seconds"],
                "status_before_pause": processing["status"],
                "status_after_resume": after_resume["status"],
                "caption_visible_after_resume": after_resume["caption_visible"],
                "caption_text_after_resume": resumed_view["text"]})
            # Put the player back into a user pause, as the original control
            # journey did, before the prepared-interval seek.
            page.locator("video").evaluate("video=>video.pause()")
            page.wait_for_timeout(300)
            page.locator("video").evaluate("video=>video.currentTime=1.2")
            page.wait_for_timeout(800)
            assert not dialogs, dialogs
            assert request("/__fixture/state")["started"] == count
            assert len(session_posts) == posts_before_pause, session_posts
            assert "Prepared sentence 1" in snapshot(page)["text"]
            results.append(evidence(page, session_posts, case="unfinished-prepared-seek", passed=True,
                                    new_recognition_requests=len(session_posts) - posts_before_pause))

            before = snapshot(page)
            posts_before = len(session_posts)
            page.locator("video").evaluate("video=>{video.currentTime=20;video.currentTime=21;video.currentTime=22}")
            page.wait_for_timeout(1200)
            dismissed = snapshot(page)
            assert len(dialogs) == 1, dialogs
            assert request("/__fixture/state")["started"] == count
            assert len(session_posts) == posts_before, session_posts
            assert abs(dismissed["time"] - before["time"]) < .2, (before, dismissed)
            results.append(evidence(page, session_posts, case="unfinished-outside-seek-dismiss",
                                    passed=True, confirmation_count=1,
                                    new_recognition_requests=len(session_posts) - posts_before))

            decision["accept"] = True
            posts_before = len(session_posts)
            old_engine_id = request("/__fixture/state")["lisca.engines"][-1]["id"]
            page.locator("video").evaluate("video=>video.currentTime=20")
            page.wait_for_function("document.querySelector('video').currentTime>=20.2", timeout=15000)
            following = request("/__fixture/state")
            assert following["started"] == count + 1, following
            assert following["active"] == 1, following
            assert len(dialogs) == 2, dialogs
            assert len(session_posts) == posts_before + 1, session_posts
            assert session_posts[-1]["start_at"] == 20, session_posts
            wait_engine_closed(page, old_engine_id)
            engines = request("/__fixture/state")["lisca.engines"]
            assert engines[-1]["closed"] is False, engines[-1]
            page.wait_for_timeout(600)
            fed = request("/__fixture/state")["lisca.engines"][-1]["feed_observations"]
            assert fed and fed[-1]["through"] > .2, fed
            results.append(evidence(page, session_posts, case="unfinished-outside-seek-accept",
                                    passed=True, restart_position=session_posts[-1]["start_at"],
                                    active_recognizers=1, old_engine_closed=True,
                                    new_engine_id=engines[-1]["id"],
                                    new_engine_fed_seconds=round(fed[-1]["through"], 2),
                                    new_recognition_requests=len(session_posts) - posts_before))

            posts_before_hold = len(session_posts)
            long_pause = hold(page, 30)
            assert "已生成" not in long_pause["before"]["status"], long_pause["before"]
            old_engine_id = request("/__fixture/state")["lisca.engines"][-1]["id"]
            before_resume = request("/__fixture/state")["started"]
            page.locator("video").evaluate("video=>video.play()")
            page.wait_for_function("time=>document.querySelector('video').currentTime>time+.25",
                                   arg=long_pause["after"]["time"], timeout=15000)
            resumed = request("/__fixture/state")
            assert resumed["started"] == before_resume + 1, resumed
            assert len(session_posts) == posts_before_hold + 1, session_posts
            assert abs(session_posts[-1]["start_at"] - long_pause["after"]["time"]) < .2, session_posts
            assert resumed["active"] == 1, resumed
            wait_engine_closed(page, old_engine_id)
            results.append(evidence(page, session_posts, case="unfinished-long-pause-resume-position",
                                    passed=True, pause_seconds=30,
                                    restart_position=session_posts[-1]["start_at"],
                                    old_engine_closed=True,
                                    new_recognition_requests=len(session_posts) - posts_before_hold))

            request("/__fixture/scenario", {"mode": "normal"})
            posts_before_switch = len(session_posts)
            before_switch = request("/__fixture/state")["started"]
            page.locator("#file").set_input_files(fixture["media"]["normal"])
            page.wait_for_function("document.querySelector('#url').value.endsWith('normal.mp4')",
                                   timeout=15000)
            page.locator("#start").click()
            page.wait_for_function("""() => document.querySelector('video').currentTime>.3 &&
                document.querySelector('#current').innerText.includes('第一句')""", timeout=15000)
            switched = snapshot(page)
            assert "Prepared sentence" not in switched["history"], switched
            assert request("/__fixture/state")["started"] == before_switch + 1
            assert request("/__fixture/state")["active"] == 1
            assert len(session_posts) == posts_before_switch + 1, session_posts
            results.append(evidence(page, session_posts, case="upload-switch-isolates-previous-session",
                                    passed=True, snapshot=switched,
                                    new_recognition_requests=len(session_posts) - posts_before_switch))
            assert not errors, errors
        finally:
            stop_if_active(page)
            report = {"simulated_recognition": True, "real_accuracy_tested": False,
                      "at_unix_seconds": time.time(), "results": results,
                      "session_post_requests": session_posts, "page_errors": errors,
                      "test_files": {"controls": file_sha256(Path(__file__).resolve())},
                      "candidate": candidate_identity(),
                      "inputs": {name: file_sha256(path)
                                 for name, path in fixture["media"].items()}}
            (directory / "controls-report.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(report, ensure_ascii=False), flush=True)
            browser.close()


if __name__ == "__main__":
    main()
