"""Delay real session responses to exercise cancellation and ownership races."""
import hashlib
import json
from pathlib import Path
import subprocess
import time

from playwright.sync_api import Error, sync_playwright

from e2e_original_release import launch_browser, BASE, ROOT, configure, request, snapshot, stop_if_active


# Hold a real server frame at the WebSocket transport boundary instead of
# calling the page's private receiveMessage(). The wrapper keeps the original
# onmessage handler, records which socket/handler produced each held frame, and
# can later deliver a MessageEvent to that exact old handler. It never touches
# generation, recognition or caption business state.
LATE_WS_INIT_SCRIPT = r"""
(() => {
  const Native = window.WebSocket;
  if (!Native) return;
  const nativeOnMessage = Object.getOwnPropertyDescriptor(Native.prototype, 'onmessage');
  if (!nativeOnMessage || !nativeOnMessage.set) return;
  const handlers = new WeakMap();
  const sockets = new WeakMap();
  const state = {nextSocket: 1, nextHandler: 1, sockets: [], assignments: [],
                 held: [], deliveries: [], hold: null, errors: []};
  window.__issue103LateWs = state;
  function rememberError(error) {
    state.errors.push(String(error && error.stack || error));
  }
  try {
    function WrappedWebSocket(url, protocols) {
      const ws = protocols === undefined ? new Native(url) : new Native(url, protocols);
      const info = {id: state.nextSocket++, url: String(url), created_ms: performance.now()};
      sockets.set(ws, info);
      state.sockets.push(info);
      return ws;
    }
    WrappedWebSocket.prototype = Native.prototype;
    for (const name of ['CONNECTING', 'OPEN', 'CLOSING', 'CLOSED']) {
      Object.defineProperty(WrappedWebSocket, name, {value: Native[name]});
    }
    window.WebSocket = WrappedWebSocket;
    Object.defineProperty(Native.prototype, 'onmessage', {
      configurable: true,
      enumerable: true,
      get() { return handlers.get(this) || null; },
      set(handlerOrNull) {
        const socket = this;
        const info = sockets.get(socket) || {id: null, url: String(socket.url || '')};
        const handler = typeof handlerOrNull === 'function' ? handlerOrNull : null;
        if (!handler) {
          handlers.set(socket, null);
          nativeOnMessage.set.call(socket, null);
          return;
        }
        const handlerId = state.nextHandler++;
        handlers.set(socket, handler);
        state.assignments.push({socket_id: info.id, handler_id: handlerId,
          url: info.url, handler_source: String(handler),
          assigned_ms: performance.now()});
        const transportDelivery = function(event) {
          const rule = state.hold;
          if (rule && rule.remaining > 0) {
            let payload = null;
            try { payload = JSON.parse(event.data); } catch (error) { rememberError(error); }
            const sentenceId = payload && payload.sentence_id;
            if (payload && rule.types.includes(payload.type)
                && typeof payload.text === 'string' && payload.text.length > 0
                && (sentenceId == null || Number(sentenceId) >= rule.minSentenceId)) {
              // The real server frame is parked here, before the page handler;
              // subsequent frames keep flowing normally.
              state.held.push({id: state.held.length + 1, socket_id: info.id,
                socket_url: info.url, handler_id: handlerId,
                handler_source: String(handler), original_data: event.data,
                original_payload: payload, hold_rule: JSON.parse(JSON.stringify(rule)),
                held_ms: performance.now(), handler: handler, deliveries: 0});
              rule.remaining -= 1;
              return;
            }
          }
          return handler.call(socket, event);
        };
        nativeOnMessage.set.call(socket, transportDelivery);
      }
    });
  } catch (error) {
    rememberError(error);
    window.WebSocket = Native;
  }
  state.arm = (types, count, minSentenceId) => {
    state.hold = {types, remaining: count, minSentenceId: minSentenceId || 0,
                  armed_ms: performance.now()};
    return JSON.parse(JSON.stringify(state.hold));
  };
  state.deliver = (heldId, marker) => {
    const held = state.held.find(item => item.id === heldId);
    if (!held) throw new Error('unknown held frame ' + heldId);
    const payload = JSON.parse(held.original_data);
    payload.text = String(payload.text) + ' ' + marker;
    const data = JSON.stringify(payload);
    let ok = true, error = null;
    try {
      // Explicitly call the exact old onmessage function retained on this
      // socket. The marker makes any accepted pollution unambiguous in history.
      held.handler.call(null, new MessageEvent('message', {data}));
    } catch (failure) {
      ok = false;
      error = String(failure && failure.stack || failure);
    }
    held.deliveries += 1;
    const record = {held_id: held.id, socket_id: held.socket_id,
      handler_id: held.handler_id, handler_source: held.handler_source,
      handler_called: true, ok, error, marker, injected_data: data,
      delivered_ms: performance.now()};
    state.deliveries.push(record);
    return JSON.parse(JSON.stringify(record));
  };
  state.report = () => JSON.parse(JSON.stringify({
    sockets: state.sockets,
    assignments: state.assignments,
    hold: state.hold,
    held: state.held.map(item => ({
      id: item.id, socket_id: item.socket_id, socket_url: item.socket_url,
      handler_id: item.handler_id, handler_source: item.handler_source,
      original_data: item.original_data, original_payload: item.original_payload,
      hold_rule: item.hold_rule, held_ms: item.held_ms,
      deliveries: item.deliveries, last_delivery: (state.deliveries
        .filter(delivery => delivery.held_id === item.id).at(-1) || null)})),
    deliveries: state.deliveries,
    errors: state.errors
  }));
})();
"""


def file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def candidate_identity():
    """Identify the uncommitted candidate the browser exercised."""
    head = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
    diff = subprocess.check_output(["git", "-C", str(ROOT), "diff", "HEAD"])
    return {"head": head, "worktree_diff_sha256": hashlib.sha256(diff).hexdigest()}


def main():
    fixture = request("/__fixture/state")
    assert fixture.get("simulated_recognition") is True
    directory = ROOT / "logs" / "original-release-browser"
    directory.mkdir(parents=True, exist_ok=True)
    results, errors = [], []
    pending = {}
    control = {"hold_next": True}
    with sync_playwright() as playwright:
        browser = launch_browser(playwright)
        page = browser.new_page()
        page.add_init_script(script=LATE_WS_INIT_SCRIPT)
        page.on("pageerror", lambda error: errors.append(str(error)))
        post_requests, post_tickets, deletes = [], [], []

        def handle_request(outgoing):
            # A request event exists even while its response is still pending.
            if outgoing.method == "POST" and outgoing.url.endswith("/api/cloud/sessions"):
                data = outgoing.post_data_json or {}
                post_requests.append({"start_at": data.get("start_at"), "mode": data.get("mode")})

        def handle_response(response):
            outgoing = response.request
            if outgoing.method == "POST" and outgoing.url.endswith("/api/cloud/sessions"):
                try:
                    post_tickets.append(response.json().get("session"))
                except Error:
                    post_tickets.append(None)
            elif outgoing.method == "DELETE" and "/api/cloud/sessions/" in outgoing.url:
                try:
                    body = response.json()
                except Error:
                    body = None
                deletes.append({"token": outgoing.url.rsplit("/", 1)[-1],
                                "status": response.status, "body": body})

        page.on("request", handle_request)
        page.on("response", handle_response)

        def hold_response(route):
            if control["hold_next"]:
                control["hold_next"] = False
                pending["response"] = route.fetch()
                pending["route"] = route
            else:
                route.continue_()

        def wait_pending():
            deadline = time.monotonic() + 10
            while "route" not in pending and time.monotonic() < deadline:
                page.wait_for_timeout(50)
            assert "route" in pending, "Session response was not intercepted"

        def release():
            route, response = pending.pop("route"), pending.pop("response")
            route.fulfill(response=response)

        def wait_engine(deadline_seconds):
            """Test-side wait; not a product time limit for cancellation."""
            started = time.monotonic()
            deadline = started + deadline_seconds
            while time.monotonic() < deadline:
                state = request("/__fixture/state")
                if state["active"] == 0:
                    return state, round((time.monotonic() - started) * 1000)
                page.wait_for_timeout(50)
            raise AssertionError("recognition did not close in the test wait window")

        page.route("**/api/cloud/sessions", hold_response)
        try:
            configure(page)
            request("/__fixture/scenario", {"mode": "controls"})
            count = request("/__fixture/state")["started"]
            requests_before = len(post_requests)
            tickets_before = len(post_tickets)
            page.locator("#url").fill(fixture["media"]["normal"])
            page.locator("#start").click()
            wait_pending()
            # Both requests use real server responses; only their browser
            # delivery order changes, as can happen on a slow network.
            page.locator("#file").set_input_files(fixture["media"]["long"])
            page.wait_for_function("document.querySelector('#url').value.endsWith('long.mp4')",
                                   timeout=15000)
            page.locator("#start").click()
            page.wait_for_function("""() => document.querySelector('video').currentTime>.3 &&
                document.querySelector('#current').innerText.includes('Prepared sentence')""", timeout=15000)
            release()
            page.wait_for_timeout(1000)
            state = request("/__fixture/state")
            session_posts = len(post_requests) - requests_before
            recognizers_started = state["started"] - count
            assert session_posts == 2, post_requests
            assert len(post_tickets) - tickets_before == 2, post_tickets
            assert recognizers_started == 1, state
            assert state["active"] == 1, state
            duration = page.locator("video").evaluate("video=>video.duration")
            assert 12 <= duration < 12.2, duration
            results.append({"case": "late-created-session-cannot-replace-new-file", "passed": True,
                            "session_post_requests": session_posts,
                            "session_post_responses": len(post_tickets) - tickets_before,
                            "recognizer_started": recognizers_started,
                            "active_recognizers": 1,
                            "late_response_adopted": False,
                            "snapshot": snapshot(page)})
            stop_if_active(page)
            page.wait_for_timeout(300)

            configure(page)
            control["hold_next"] = True
            count = request("/__fixture/state")["started"]
            requests_before = len(post_requests)
            page.locator("#url").fill(fixture["media"]["normal"])
            page.locator("#start").click()
            wait_pending()
            assert page.locator("#stop").is_visible(), "Stop must be available while a session request is pending"
            page.locator("#stop").click()
            release()
            page.wait_for_timeout(1500)
            state = request("/__fixture/state")
            assert state["started"] == count and state["active"] == 0, state
            assert len(post_requests) == requests_before + 1, post_requests
            assert "停止" in snapshot(page)["status"]
            results.append({"case": "stop-before-session-response", "passed": True,
                            "session_post_requests": len(post_requests) - requests_before,
                            "recognizer_started": state["started"] - count})

            # Recognition already working: captions are visible, the media has
            # not completed, and the engine is still receiving audio before the
            # user presses the actual stop control.
            configure(page)
            request("/__fixture/scenario", {"mode": "controls"})
            before = request("/__fixture/state")
            requests_before = len(post_requests)
            tickets_before = len(post_tickets)
            page.locator("#url").fill(fixture["media"]["controls"])
            page.locator("#start").click()
            page.wait_for_function("""() => document.querySelector('video').currentTime>.3 &&
                document.querySelector('#current').innerText.includes('Prepared sentence')""", timeout=15000)
            running = request("/__fixture/state")
            visible = snapshot(page)
            assert running["started"] == before["started"] + 1, (before, running)
            assert running["active"] == 1, running
            assert visible["text"], visible
            assert "已生成" not in visible["status"], visible
            assert running["audio_seconds"] > 0, running
            assert len(post_requests) == requests_before + 1, post_requests
            assert len(post_tickets) == tickets_before + 1, post_tickets
            token = post_tickets[-1]
            assert token, post_tickets
            working_engine = running["lisca.engines"][-1]
            assert working_engine["closed"] is False, working_engine
            assert working_engine["feed_observations"], working_engine
            engine_fed = working_engine["feed_observations"][-1]["through"]
            assert engine_fed > 0, working_engine
            media_before = visible["time"]
            audio_before = running["audio_seconds"]

            page.locator("#stop").click()
            page.wait_for_function("document.querySelector('#status').innerText.includes('停止')",
                                   timeout=3000)
            stopping = snapshot(page)["status"]
            deletion = None
            deadline = time.monotonic() + 10
            while deletion is None and time.monotonic() < deadline:
                deletion = next((item for item in deletes if item["token"] == token), None)
                if deletion is None:
                    page.wait_for_timeout(50)
            assert deletion is not None, deletes
            assert deletion["status"] == 200 and deletion["body"] == {"ok": True}, deletion
            # The page-side wait only bounds the test; it is not a product limit.
            closed, close_ms = wait_engine(10)
            observation = closed["lisca.engines"][-1]
            assert observation["closed"] is True, observation
            assert closed["started"] == before["started"] + 1, closed
            assert closed["active"] == 0, closed
            # Observation window for "no revival"; 3 s is a test window and is
            # not presented as a specification-mandated product deadline.
            window_start = request("/__fixture/state")
            posts_at_window_start = len(post_requests)
            tickets_at_window_start = len(post_tickets)
            window_engine_start = next(item for item in window_start["lisca.engines"]
                                       if item["id"] == working_engine["id"])
            page.wait_for_timeout(3000)
            window_end = request("/__fixture/state")
            window_engine_end = next(item for item in window_end["lisca.engines"]
                                     if item["id"] == working_engine["id"])
            observation_window = {"seconds": 3.0,
                                  "audio_seconds_start": window_start["audio_seconds"],
                                  "audio_seconds_end": window_end["audio_seconds"],
                                  "audio_seconds_delta": (window_end["audio_seconds"]
                                                          - window_start["audio_seconds"]),
                                  "audio_seconds_identical": (window_end["audio_seconds"]
                                                              == window_start["audio_seconds"]),
                                  "feed_observations_start": len(window_engine_start["feed_observations"]),
                                  "feed_observations_end": len(window_engine_end["feed_observations"]),
                                  "started_start": window_start["started"],
                                  "started_end": window_end["started"],
                                  "active_start": window_start["active"],
                                  "active_end": window_end["active"],
                                  "session_post_requests_start": posts_at_window_start,
                                  "session_post_requests_end": len(post_requests),
                                  "session_post_responses_start": tickets_at_window_start,
                                  "session_post_responses_end": len(post_tickets)}
            assert window_end["started"] == window_start["started"] == closed["started"], window_end
            assert window_end["active"] == 0, window_end
            # After the engine is closed the accumulated PCM value must not move
            # at all: the same float is compared exactly, with no tolerance.
            assert window_end["audio_seconds"] == window_start["audio_seconds"], (
                window_start, window_end)
            assert len(window_engine_end["feed_observations"]) == len(
                window_engine_start["feed_observations"]), (window_engine_start, window_engine_end)
            assert len(post_requests) == posts_at_window_start, post_requests
            assert len(post_tickets) == tickets_at_window_start, post_tickets
            final = snapshot(page)
            assert "已停止" in final["status"], final
            assert final["paused"] is True, final
            assert page.locator("#stop").is_hidden() and page.locator("#start").is_visible()
            results.append({"case": "stop-working-recognition", "passed": True,
                            "session_token_matched": True, "delete_status": deletion["status"],
                            "session_post_requests": len(post_requests) - requests_before,
                            "session_post_responses": len(post_tickets) - tickets_before,
                            "recognizer_started": closed["started"] - before["started"],
                            "engine_closed": observation["closed"],
                            "engine_close_wait_ms": close_ms,
                            "media_position": media_before,
                            "started": closed["started"], "active": closed["active"],
                            "audio_seconds_before": audio_before,
                            "caption_visible": bool(visible["text"]),
                            "status_before_cancel": visible["status"],
                            "engine_fed_seconds_before_cancel": round(engine_fed, 2),
                            "observation_window": observation_window,
                            "status_after_click": stopping, "final_status": final["status"]})
            # A late frame from the old generation at the WebSocket transport
            # boundary: keep one real server frame undelivered, press the real
            # STOP control, replay that frame into the retained old handler, and
            # then start new content and replay the same frame again. The frame
            # text receives a unique marker so any leaked acceptance is visible.
            def late_ws_report():
                return page.evaluate("() => window.__issue103LateWs.report()")

            def compact_state(state, engine_id=None):
                engine = next((item for item in state.get("lisca.engines", [])
                               if engine_id is None or item["id"] == engine_id), None)
                return {"started": state["started"], "active": state["active"],
                        "audio_seconds": state["audio_seconds"],
                        "engine_id": engine["id"] if engine else None,
                        "engine_closed": engine["closed"] if engine else None,
                        "engine_feed_count": len(engine["feed_observations"]) if engine else None,
                        "engine_count": len(state.get("lisca.engines", []))}

            def media_facts():
                return page.evaluate("""() => {
                  const video = document.querySelector('video');
                  return {src: video.currentSrc || '',
                          duration: Number.isFinite(video.duration) ? video.duration : null,
                          ready_state: video.readyState};
                }""")

            run_id = (time.strftime("%Y%m%dT%H%M%S", time.localtime()) + "-"
                      + str(time.time_ns() % 1000000))
            configure(page)
            request("/__fixture/scenario", {"mode": "controls"})
            late_before = request("/__fixture/state")
            late_posts_before = len(post_requests)
            late_tickets_before = len(post_tickets)
            page.locator("#url").fill(fixture["media"]["controls"])
            page.locator("#start").click()
            page.wait_for_function("""() => document.querySelector('video').currentTime>.3 &&
                document.querySelector('#current').innerText.includes('Prepared sentence')""",
                                   timeout=15000)
            late_running = request("/__fixture/state")
            late_visible = snapshot(page)
            assert late_running["started"] == late_before["started"] + 1, (
                late_before, late_running)
            assert late_running["active"] == 1, late_running
            assert late_visible["text"], late_visible
            assert len(post_requests) == late_posts_before + 1, post_requests
            assert len(post_tickets) == late_tickets_before + 1, post_tickets
            late_token = post_tickets[-1]
            assert late_token, post_tickets
            old_engine_id = late_running["lisca.engines"][-1]["id"]
            assert late_running["lisca.engines"][-1]["closed"] is False, late_running

            # Hold the next real subtitle/preview after sentence 3. Sentence 4
            # is still fresh for the later new-content generation, so a missing
            # generation guard would accept it and append the marker to history.
            arm_rule = page.evaluate(
                "() => window.__issue103LateWs.arm(['subtitle', 'preview'], 1, 4)")
            assert arm_rule["remaining"] == 1, arm_rule
            deadline = time.monotonic() + 30
            late_report = late_ws_report()
            while not late_report["held"] and time.monotonic() < deadline:
                page.wait_for_timeout(100)
                late_report = late_ws_report()
            assert len(late_report["held"]) == 1, late_report
            assert not late_report["errors"], late_report["errors"]
            held = late_report["held"][0]
            held_payload = held["original_payload"]
            assert held_payload["type"] in ("subtitle", "preview"), held
            assert held_payload.get("text"), held
            assert f"session={late_token}" in held["socket_url"], (late_token, held["socket_url"])
            old_assignments = [item for item in late_report["assignments"]
                               if item["socket_id"] == held["socket_id"]]
            assert old_assignments, late_report["assignments"]
            assert old_assignments[-1]["handler_id"] == held["handler_id"], (
                old_assignments, held["handler_id"])
            held_snapshot = snapshot(page)
            assert held_payload["text"] not in held_snapshot["history"], (
                "held frame was already delivered before the hold", held_payload, held_snapshot)
            late_working = request("/__fixture/state")
            assert late_working["active"] == 1, late_working

            page.locator("#stop").click()
            page.wait_for_function("document.querySelector('#status').innerText.includes('停止')",
                                   timeout=3000)
            deletion = None
            deadline = time.monotonic() + 10
            while deletion is None and time.monotonic() < deadline:
                deletion = next((item for item in deletes if item["token"] == late_token), None)
                if deletion is None:
                    page.wait_for_timeout(50)
            assert deletion is not None, deletes
            assert deletion["status"] == 200 and deletion["body"] == {"ok": True}, deletion
            late_closed, late_close_ms = wait_engine(10)
            old_closed_engine = next(item for item in late_closed["lisca.engines"]
                                     if item["id"] == old_engine_id)
            assert old_closed_engine["closed"] is True, old_closed_engine
            assert late_closed["started"] == late_before["started"] + 1, late_closed
            assert late_closed["active"] == 0, late_closed
            page.wait_for_function(
                "document.querySelector('#status').innerText.trim() === '已停止'", timeout=5000)
            page.wait_for_timeout(300)
            stop_state = request("/__fixture/state")
            stop_snapshot = snapshot(page)
            stop_media = media_facts()
            stop_posts = len(post_requests)
            stop_tickets = len(post_tickets)
            stop_engine = next(item for item in stop_state["lisca.engines"]
                               if item["id"] == old_engine_id)
            assert stop_engine["closed"] is True, stop_engine
            assert stop_state["started"] == late_before["started"] + 1, stop_state
            assert stop_state["active"] == 0, stop_state
            assert stop_posts == late_posts_before + 1, post_requests
            assert stop_tickets == late_tickets_before + 1, post_tickets
            assert held_payload["text"] not in stop_snapshot["history"], (
                "held frame was already delivered before the stop replay",
                held_payload, stop_snapshot)

            marker_stop = f"[LATE-WS:{run_id}:after-stop]"
            stop_delivery = page.evaluate(
                "([heldId, marker]) => window.__issue103LateWs.deliver(heldId, marker)",
                [held["id"], marker_stop])
            assert stop_delivery["handler_called"] is True, stop_delivery
            assert stop_delivery["ok"] is True, stop_delivery
            assert stop_delivery["handler_id"] == held["handler_id"], stop_delivery
            assert stop_delivery["socket_id"] == held["socket_id"], stop_delivery
            page.wait_for_timeout(300)
            stop_after_state = request("/__fixture/state")
            stop_after_snapshot = snapshot(page)
            stop_after_media = media_facts()
            stop_after_posts = len(post_requests)
            stop_after_tickets = len(post_tickets)
            stop_after_engine = next(item for item in stop_after_state["lisca.engines"]
                                     if item["id"] == old_engine_id)
            assert stop_after_snapshot == stop_snapshot, (stop_snapshot, stop_after_snapshot)
            assert stop_after_media == stop_media, (stop_media, stop_after_media)
            assert stop_after_state["started"] == stop_state["started"], (
                stop_state, stop_after_state)
            assert stop_after_state["active"] == 0, stop_after_state
            assert stop_after_state["audio_seconds"] == stop_state["audio_seconds"], (
                stop_state, stop_after_state)
            assert len(stop_after_engine["feed_observations"]) == len(
                stop_engine["feed_observations"]), (stop_engine, stop_after_engine)
            assert stop_after_posts == stop_posts, post_requests
            assert stop_after_tickets == stop_tickets, post_tickets
            assert marker_stop not in stop_after_snapshot["text"], stop_after_snapshot
            assert marker_stop not in stop_after_snapshot["history"], stop_after_snapshot
            assert marker_stop not in stop_after_snapshot["status"], stop_after_snapshot

            # New content on the same page and init script: this clears
            # captionRevisions in connect(), so the old sentence 4 is fresh for
            # the new generation; only the generation guard can reject it.
            request("/__fixture/scenario", {"mode": "controls"})
            page.locator("#url").fill(fixture["media"]["controls"])
            page.locator("#start").click()
            page.wait_for_function("""() => document.querySelector('video').currentTime>.3 &&
                document.querySelector('#current').innerText.includes('Prepared sentence')""",
                                   timeout=15000)
            new_before_state = request("/__fixture/state")
            new_before_snapshot = snapshot(page)
            new_before_media = media_facts()
            new_before_posts = len(post_requests)
            new_before_tickets = len(post_tickets)
            assert new_before_state["started"] == late_before["started"] + 2, (
                late_before, new_before_state)
            assert new_before_state["active"] == 1, new_before_state
            assert new_before_posts == late_posts_before + 2, post_requests
            assert new_before_tickets == late_tickets_before + 2, post_tickets
            new_token = post_tickets[-1]
            assert new_token and new_token != late_token, post_tickets
            new_report = late_ws_report()
            assert not new_report["errors"], new_report["errors"]
            new_sockets = [item for item in new_report["sockets"]
                           if f"session={new_token}" in item["url"]]
            assert new_sockets, new_report["sockets"]
            new_socket = new_sockets[-1]
            new_assignments = [item for item in new_report["assignments"]
                               if item["socket_id"] == new_socket["id"]]
            assert new_assignments, new_report["assignments"]
            new_handler = new_assignments[-1]
            assert new_handler["handler_id"] != held["handler_id"], (new_handler, held)
            old_assignments = [item for item in new_report["assignments"]
                               if item["socket_id"] == held["socket_id"]]
            assert old_assignments and old_assignments[-1]["handler_id"] == held["handler_id"], (
                old_assignments, held)
            assert held_payload["text"] not in new_before_snapshot["history"], (
                held_payload, new_before_snapshot)
            new_engine_id = new_before_state["lisca.engines"][-1]["id"]
            assert new_before_state["lisca.engines"][-1]["closed"] is False, new_before_state

            marker_new = f"[LATE-WS:{run_id}:new-content]"
            new_delivery = page.evaluate(
                "([heldId, marker]) => window.__issue103LateWs.deliver(heldId, marker)",
                [held["id"], marker_new])
            assert new_delivery["handler_called"] is True, new_delivery
            assert new_delivery["ok"] is True, new_delivery
            assert new_delivery["handler_id"] == held["handler_id"], new_delivery
            assert new_delivery["handler_id"] != new_handler["handler_id"], new_delivery
            page.wait_for_timeout(300)
            new_after_state = request("/__fixture/state")
            new_after_snapshot = snapshot(page)
            new_after_media = media_facts()
            new_after_posts = len(post_requests)
            new_after_tickets = len(post_tickets)
            new_engine = next(item for item in new_after_state["lisca.engines"]
                              if item["id"] == new_engine_id)
            assert new_after_state["started"] == new_before_state["started"], (
                new_before_state, new_after_state)
            assert new_after_state["active"] == 1, new_after_state
            assert new_engine["closed"] is False, new_engine
            assert new_after_posts == new_before_posts, post_requests
            assert new_after_tickets == new_before_tickets, post_tickets
            assert new_after_snapshot["paused"] is False, new_after_snapshot
            assert new_after_media["src"] == new_before_media["src"], (
                new_before_media, new_after_media)
            assert new_after_media["duration"] == new_before_media["duration"], (
                new_before_media, new_after_media)
            assert new_after_snapshot["time"] >= new_before_snapshot["time"] - 0.05, (
                new_before_snapshot, new_after_snapshot)
            assert marker_new not in new_after_snapshot["text"], new_after_snapshot
            assert marker_new not in new_after_snapshot["history"], new_after_snapshot
            assert marker_new not in new_after_snapshot["status"], new_after_snapshot
            assert "已停止" not in new_after_snapshot["status"], new_after_snapshot

            if page.locator("#stop").is_visible():
                page.locator("#stop").click()
                page.wait_for_function(
                    "document.querySelector('#status').innerText.includes('已停止')", timeout=5000)
                wait_engine(10)
            results.append({
                "case": "late-old-generation-frame-after-stop-and-new-content",
                "passed": True,
                "method": ("add_init_script wrapped the native WebSocket onmessage "
                           "transport; retained the exact old handler and delivered "
                           "a real held MessageEvent to it; no private receiveMessage "
                           "call and no generation/business-state mutation"),
                "run_id": run_id,
                "held_frame": {
                    "type": held_payload["type"],
                    "sentence_id": held_payload.get("sentence_id"),
                    "revision": held_payload.get("revision"),
                    "beg": held_payload.get("beg"),
                    "end": held_payload.get("end"),
                    "original_text": held_payload.get("text"),
                    "original_payload_sha256": hashlib.sha256(
                        held["original_data"].encode()).hexdigest(),
                    "socket_id": held["socket_id"],
                    "handler_id": held["handler_id"],
                    "handler_source": held["handler_source"],
                    "session_token_sha256": hashlib.sha256(late_token.encode()).hexdigest(),
                    "held_at_ms": held["held_ms"],
                    "hold_rule": held["hold_rule"],
                    "withheld_before_stop": True,
                    "handler_was_old_socket_assignment": True},
                "old_session": {
                    "engine_id": old_engine_id,
                    "started": late_running["started"],
                    "active": late_running["active"],
                    "posts": late_posts_before + 1,
                    "responses": late_tickets_before + 1,
                    "delete_status": deletion["status"],
                    "engine_close_wait_ms": late_close_ms},
                "after_stop_replay": {
                    "marker": marker_stop,
                    "injected_payload_sha256": hashlib.sha256(
                        stop_delivery["injected_data"].encode()).hexdigest(),
                    "delivered_handler_id": stop_delivery["handler_id"],
                    "handler_called": stop_delivery["handler_called"],
                    "ok": stop_delivery["ok"],
                    "snapshot_before": stop_snapshot,
                    "snapshot_after": stop_after_snapshot,
                    "media_before": stop_media,
                    "media_after": stop_after_media,
                    "state_before": compact_state(stop_state, old_engine_id),
                    "state_after": compact_state(stop_after_state, old_engine_id),
                    "posts_before": stop_posts, "posts_after": stop_after_posts,
                    "responses_before": stop_tickets, "responses_after": stop_after_tickets,
                    "marker_present": False,
                    "audio_seconds_identical": (
                        stop_after_state["audio_seconds"] == stop_state["audio_seconds"]),
                    "feed_observations_identical": (
                        len(stop_after_engine["feed_observations"])
                        == len(stop_engine["feed_observations"])),
                    "engine_count_identical": (
                        len(stop_after_state["lisca.engines"])
                        == len(stop_state["lisca.engines"]))},
                "new_content_replay": {
                    "session_token_sha256": hashlib.sha256(new_token.encode()).hexdigest(),
                    "new_socket_id": new_socket["id"],
                    "new_handler_id": new_handler["handler_id"],
                    "old_handler_id": held["handler_id"],
                    "delivered_handler_id": new_delivery["handler_id"],
                    "delivery_went_to_old_handler": (
                        new_delivery["handler_id"] == held["handler_id"]
                        and new_delivery["handler_id"] != new_handler["handler_id"]),
                    "marker": marker_new,
                    "injected_payload_sha256": hashlib.sha256(
                        new_delivery["injected_data"].encode()).hexdigest(),
                    "snapshot_before": new_before_snapshot,
                    "snapshot_after": new_after_snapshot,
                    "media_before": new_before_media,
                    "media_after": new_after_media,
                    "state_before": compact_state(new_before_state, new_engine_id),
                    "state_after": compact_state(new_after_state, new_engine_id),
                    "posts_before": new_before_posts, "posts_after": new_after_posts,
                    "responses_before": new_before_tickets,
                    "responses_after": new_after_tickets,
                    "marker_present": False,
                    "old_sentence_fresh_for_new_generation": (
                        held_payload["text"] not in new_before_snapshot["history"])}})
            assert not errors, errors

        finally:
            if "route" in pending:
                try:
                    release()
                except Error:
                    pass
            stop_if_active(page)
            report = {"simulated_recognition": True, "real_accuracy_tested": False,
                      "at_unix_seconds": time.time(), "results": results, "page_errors": errors,
                      "candidate": candidate_identity(),
                      "session_post_requests": post_requests,
                      "test_files": {"lifecycle": file_sha256(Path(__file__).resolve())},
                      "inputs": {"controls_sha256": file_sha256(fixture["media"]["controls"]),
                                 "normal_sha256": file_sha256(fixture["media"]["normal"]),
                                 "long_sha256": file_sha256(fixture["media"]["long"])}}
            (directory / "lifecycle-report.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(report, ensure_ascii=False), flush=True)
            browser.close()


if __name__ == "__main__":
    main()
