"""HTTP API and evaluator view. Run:  python -m app.server   (http://127.0.0.1:8000)

Every call here is simulated: no telephony provider is contacted and no real order is sent anywhere.
"""
from __future__ import annotations

import json
import os
import threading
import time

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import actions, clock, config, db, eligibility, importer, orders, recommend, session as sessions, trail, voice
from .dialogue import CallBlocked, DialogueManager
from .nlu import make_nlu

STATIC = config.ROOT / "app" / "static"

# Agent audio handed to a client: (session, utterance) -> (duration in ms, time served). Used only to sanity-check a
# client's "playback completed" report. In-memory and per process, like the per-session turn lock (single node).
_SERVED_AUDIO: dict[tuple[str, int], tuple[int, float]] = {}
_SERVED_LOCK = threading.Lock()
TURN_META_KEYS = ("stt_confidence", "lang_hint", "source", "in_reply_to", "client_turn_id", "barge_in", "interrupted_utterance", "played_ms", "duration_ms")

LANGUAGE_CAPABILITY = [
    {"language": "Hindi / Hinglish", "code": "hi", "understanding": "automated text tests", "audio": "automated browser-audio test with a synthetic speaker", "human_tested": False},
    {"language": "English", "code": "en", "understanding": "automated text tests", "audio": "automated browser-audio test with a synthetic speaker", "human_tested": False},
    {"language": "Marathi", "code": "mr", "understanding": "automated text tests; wording not reviewed by a native speaker",
     "audio": "automated browser-audio test; the synthetic speaker and the assistant both use a Hindi voice reading Marathi", "human_tested": False},
]


def get_conn():
    conn = db.connect(config.DB_PATH)
    db.init_schema(conn)
    if conn.execute("SELECT COUNT(*) FROM retailers").fetchone()[0] == 0:
        report = importer.import_workbook(conn)
        if not report.ok:
            raise RuntimeError(f"workbook import failed: {report.errors[:3]}")
    return conn


def ok(payload, status: int = 200) -> JSONResponse:
    return JSONResponse(payload, status_code=status)


def _rows(conn, sql: str, params: tuple = ()) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, params)]


def index(request: Request):
    return FileResponse(STATIC / "index.html")


def health(request: Request):
    conn = get_conn()
    try:
        nlu = make_nlu()
        model = getattr(nlu, "model", None)
        keys = {"openai": config.OPENAI_API_KEY, "gemini": config.GEMINI_API_KEY, "anthropic": config.ANTHROPIC_API_KEY}
        key_configured = bool(keys.get(nlu.name))
        verified = bool(model and conn.execute(
            "SELECT 1 FROM transcript WHERE speaker='retailer' AND json_extract(meta_json, '$.nlu.used')=? "
            "AND json_extract(meta_json, '$.nlu_model')=? LIMIT 1", (nlu.name, model)
        ).fetchone())
        nlu_info = {"requested": config.NLU_PROVIDER, "active": nlu.name, "model": model,
                    "llm_key_configured": key_configured,
                    "reply_mode": config.LLM_REPLY_MODE if nlu.name == "anthropic" else "template",
                    "llm_live_verified": verified,
                    "note": "Each retailer turn records the parser that handled it and any fallback reason."}
        return ok({"status": "ok", "now": clock.iso(clock.get_now(conn)), "timezone": config.TIMEZONE, "nlu": nlu.name, "nlu_info": nlu_info,
                   "llm_key_configured": key_configured, "voice": voice.provider_status(), "languages": LANGUAGE_CAPABILITY,
                   "simulated": {"telephony": True, "distributor_oms": True, "inventory": True, "data": "synthetic workbook"}})
    finally:
        conn.close()


def retailers(request: Request):
    conn = get_conn()
    try:
        return ok({"now": clock.iso(clock.get_now(conn)), "retailers": eligibility.call_list(conn)})
    finally:
        conn.close()


def retailer_detail(request: Request):
    """Evaluator-only inspection view (never spoken to an unverified caller)."""
    conn = get_conn()
    try:
        rid = request.path_params["retailer_id"]
        try:
            prof = recommend.retailer_profile(conn, rid)
        except KeyError:
            return ok({"error": "unknown retailer"}, 404)
        today = clock.get_now(conn).date()
        packs = {r["sku_id"]: r["pack_size"] for r in conn.execute("SELECT sku_id, pack_size FROM products")}
        hist = [{**h.__dict__, "pack_size": packs[h.sku_id]} for h in recommend.history(conn, rid, today)]
        recs = [r.__dict__ for r in recommend.rank(conn, rid, today)[:5]]
        return ok({"profile": prof, "eligibility": eligibility.evaluate(conn, rid).as_dict(), "history": hist, "top_recommendations": recs})
    finally:
        conn.close()


async def set_clock(request: Request):
    body = await request.json()
    conn = get_conn()
    try:
        return ok({"now": clock.iso(clock.set_now(conn, body["now"]))})
    except (KeyError, ValueError) as exc:
        return ok({"error": f"bad time: {exc}"}, 400)
    finally:
        conn.close()


def _call_detail(conn, sid: str) -> dict:
    s = sessions.load(conn, sid)
    return {
        "session": s.public(),
        "transcript": _rows(conn, "SELECT id, ts, speaker, text, language, meta_json FROM transcript WHERE session_id = ? ORDER BY id", (sid,)),
        "draft_versions": _rows(conn, "SELECT version, lines_json, reason, created_at FROM draft_versions WHERE session_id = ? ORDER BY version", (sid,)),
        "order": orders.existing_order(conn, sid),
        "callbacks": _rows(conn, "SELECT * FROM callbacks WHERE session_id = ?", (sid,)),
        "handoffs": _handoffs(conn, "session_id = ?", (sid,)),
        "events": trail.for_session(conn, sid),
        "opt_outs": _rows(conn, "SELECT * FROM opt_outs WHERE session_id = ?", (sid,)),
        "demand_signals": _rows(conn, "SELECT * FROM demand_signals WHERE session_id = ?", (sid,)),
        "actions": _rows(conn, "SELECT ts, action, args_json, result_json FROM action_log WHERE session_id = ? ORDER BY id", (sid,)),
    }


def export_bundle(conn) -> dict:
    """Everything the demo has recorded, as text: every call with its transcript and decision trail, orders, tasks and stock."""
    from datetime import datetime, timezone
    session_ids = [r["session_id"] for r in conn.execute("SELECT session_id FROM call_sessions ORDER BY started_at")]
    touched = {(o["distributor_id"], l["sku_id"]) for o in (json.loads(r["payload_json"]) for r in conn.execute("SELECT payload_json FROM orders")) for l in o["lines"]}
    return {
        "export_type": "Marico telecalling prototype - demo evidence export",
        "exported_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "demo_clock": clock.iso(clock.get_now(conn)),
        "privacy": "Text only. The application never stores microphone audio.",
        "counts": {"calls": len(session_ids), "orders": conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0],
                   "callbacks": conn.execute("SELECT COUNT(*) FROM callbacks").fetchone()[0], "handoffs": conn.execute("SELECT COUNT(*) FROM handoffs").fetchone()[0],
                   "opt_outs": conn.execute("SELECT COUNT(*) FROM opt_outs").fetchone()[0]},
        "orders": [json.loads(r["payload_json"]) for r in conn.execute("SELECT payload_json FROM orders ORDER BY confirmed_at")],
        "callbacks": _rows(conn, "SELECT * FROM callbacks ORDER BY id"), "handoffs": _handoffs(conn), "opt_outs": _rows(conn, "SELECT * FROM opt_outs"),
        "unmet_demand": actions.unmet_demand_summary(conn), "call_attempts": _rows(conn, "SELECT * FROM call_attempts ORDER BY attempted_at"),
        "stock_now_for_ordered_items": [{"distributor_id": d, "sku_id": k, "available_units": (conn.execute(
            "SELECT available_units FROM inventory WHERE distributor_id = ? AND sku_id = ?", (d, k)).fetchone() or [None])[0]} for d, k in sorted(touched)],
        "calls": [_call_detail(conn, sid) for sid in session_ids],
    }


def export(request: Request):
    conn = get_conn()
    try:
        bundle = export_bundle(conn)
        name = f"marico-demo-evidence-{bundle['exported_at_utc'][:19].replace(':', '-')}.json"
        return JSONResponse(bundle, headers={"Content-Disposition": f'attachment; filename="{name}"'})
    finally:
        conn.close()


def reset(request: Request):
    """Safe reset: archive what the demo recorded, then rebuild everything from the untouched workbook and clear the mock OMS outbox."""
    conn = db.connect(config.DB_PATH)
    try:
        archived = None
        try:                                                # evidence is never lost to a reset: it is written to disk first
            db.init_schema(conn)
            bundle = export_bundle(conn)
            if bundle["counts"]["calls"]:
                folder = config.DB_PATH.parent / "exports"
                folder.mkdir(parents=True, exist_ok=True)
                target = folder / f"before-reset-{bundle['exported_at_utc'][:19].replace(':', '-')}.json"
                target.write_text(json.dumps(bundle, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
                archived = {"file": str(target), "calls": bundle["counts"]["calls"], "orders": bundle["counts"]["orders"]}
        except Exception as exc:  # noqa: BLE001
            return ok({"reset": False, "error": f"could not archive the demo records before reset, so nothing was deleted: {type(exc).__name__}: {exc}"}, 500)
        report = importer.import_workbook(conn)
        if config.OMS_OUTBOX.exists():
            for f in config.OMS_OUTBOX.glob("*.json"):
                f.unlink()
        with _SERVED_LOCK:
            _SERVED_AUDIO.clear()
        return ok({"reset": report.ok, "archived": archived, "report": report.as_dict()}, 200 if report.ok else 500)
    finally:
        conn.close()


async def start_call(request: Request):
    body = await request.json()
    conn = get_conn()
    try:
        result = DialogueManager(conn).start_call(body["retailer_id"], channel=body.get("channel", "text"), demo_override=bool(body.get("demo_override")))
        return ok(result)
    except CallBlocked as blocked:
        return ok({"error": "call_blocked", "eligibility": blocked.eligibility.as_dict()}, 409)
    except KeyError as exc:
        return ok({"error": f"unknown retailer or missing field: {exc}"}, 400)
    finally:
        conn.close()


async def turn(request: Request):
    body = await request.json()
    conn = get_conn()
    try:
        meta = {k: body[k] for k in TURN_META_KEYS if body.get(k) is not None}
        return ok(await run_in_threadpool(DialogueManager(conn).handle_turn, request.path_params["session_id"], body.get("text", ""), meta))
    except KeyError:
        return ok({"error": "unknown session"}, 404)
    finally:
        conn.close()


async def audio_turn(request: Request):
    """Real audio in: WAV body -> local STT -> the same turn handler the text adapter uses."""
    provider = voice.get_provider()
    if provider is None:
        return ok({"error": "local voice provider unavailable", "status": voice.provider_status()}, 503)
    wav = await request.body()
    conn = get_conn()
    try:
        sid = request.path_params["session_id"]
        s = sessions.load(conn, sid)
        try:
            heard = await run_in_threadpool(provider.transcribe, wav, s.language)     # CPU-bound: keep the event loop free
        except (ValueError, EOFError):
            raise
        except Exception as exc:  # noqa: BLE001  (model failed to load or run: say so; the call itself is untouched)
            return _voice_failure("speech recognition", exc)
        meta = {"source": "voice:" + provider.name, "lang_hint": heard["language"], "audio_seconds": heard["audio_seconds"], "stt_seconds": heard["stt_seconds"]}
        q = request.query_params                         # turn attribution travels with the audio; the audio itself is never stored
        for key in ("in_reply_to", "interrupted_utterance", "played_ms", "duration_ms"):
            if q.get(key, "").lstrip("-").isdigit():
                meta[key] = int(q[key])
        if q.get("client_turn_id"):
            meta["client_turn_id"] = q["client_turn_id"][:64]
        if q.get("barge_in") in ("1", "true"):
            meta["barge_in"] = True
        result = await run_in_threadpool(DialogueManager(conn).handle_turn, sid, heard["text"], meta)
        result["heard"] = heard
        return ok(result)
    except KeyError:
        return ok({"error": "unknown session"}, 404)
    except (ValueError, EOFError) as exc:
        return ok({"error": f"bad audio: {exc}"}, 400)
    finally:
        conn.close()


def _voice_failure(stage: str, exc: Exception) -> JSONResponse:
    """The models are installed but failed to load or run. Report the reason and the fix; never pretend voice worked."""
    from .voice import diagnostics
    diagnostics.note_runtime_error(stage, exc)
    return ok({"error": f"local voice failed during {stage}: {type(exc).__name__}: {exc}", "voice_failed": True,
               "fix": "Run: python scripts/voice_doctor.py  and follow the first failed step. The call is unchanged; you can type your reply meanwhile."}, 503)


async def voice_diagnostics(request: Request):
    """Step-by-step reason why local voice is or is not available. ?deep=1 also loads the models and runs a spoken round trip."""
    from .voice import diagnostics
    deep = request.query_params.get("deep") in ("1", "true")
    return ok(await run_in_threadpool(diagnostics.diagnose, deep))


def tts(request: Request):
    provider = voice.get_provider()
    if provider is None:
        return ok({"error": "local voice provider unavailable"}, 503)
    text, lang = request.query_params.get("text", ""), request.query_params.get("lang", "hi")
    if not text.strip():
        return ok({"error": "no text"}, 400)
    try:
        return Response(provider.synthesize(text, lang), media_type="audio/wav")
    except Exception as exc:  # noqa: BLE001
        return _voice_failure("speech output", exc)


def utterance_audio(request: Request):
    """Speech for one agent utterance of one session. The text comes from the stored transcript, not from the client."""
    provider = voice.get_provider()
    if provider is None:
        return ok({"error": "local voice provider unavailable"}, 503)
    conn = get_conn()
    try:
        sid, uid = request.path_params["session_id"], int(request.path_params["utterance_id"])
        row = conn.execute("SELECT text, language FROM transcript WHERE id = ? AND session_id = ? AND speaker = 'agent'", (uid, sid)).fetchone()
        if row is None:
            return ok({"error": "unknown utterance"}, 404)
        try:
            audio = provider.synthesize(row["text"], row["language"] or "hi")
        except Exception as exc:  # noqa: BLE001
            return _voice_failure("speech output", exc)
        from .voice.local import wav_duration_ms
        duration = wav_duration_ms(audio)
        with _SERVED_LOCK:
            _SERVED_AUDIO[(sid, uid)] = (duration, time.monotonic())
        return Response(audio, media_type="audio/wav", headers={"X-Audio-Duration-Ms": str(duration), "Cache-Control": "no-store"})
    finally:
        conn.close()


def _playback_plausible(conn, s, uid: int, event: str, presented: str) -> tuple[bool, int | None]:
    """Could this utterance really have finished playing by now? Only 'completed' needs the check."""
    if event != "completed" or s.channel == "text" or presented == "text":
        return True, None
    with _SERVED_LOCK:
        served = _SERVED_AUDIO.get((s.session_id, uid))
    if served:
        duration, at = served
        return (time.monotonic() - at) * 1000 >= 0.8 * duration - 250, duration
    # Speech made by the browser's own synthesiser: no server audio to time against, so use a floor from the text length.
    row = conn.execute("SELECT text FROM transcript WHERE id = ? AND session_id = ?", (uid, s.session_id)).fetchone()
    issued = (s.readback or {}).get("issued_at") if (s.readback or {}).get("transcript_id") == uid else None
    if row is None or issued is None:
        return True, None
    floor_ms = max(1500, 30 * len(row["text"]))
    return (time.time() - issued) * 1000 >= floor_ms, None


async def playback(request: Request):
    """Client report: an agent utterance finished, was interrupted, or failed to play. Never creates or confirms an order."""
    body = await request.json()
    conn = get_conn()
    try:
        sid = request.path_params["session_id"]
        event = body.get("event")
        if event not in ("completed", "interrupted", "failed") or not str(body.get("utterance_id", "")).isdigit():
            return ok({"error": "expected utterance_id and event = completed | interrupted | failed"}, 400)
        uid = int(body["utterance_id"])
        s = sessions.load(conn, sid)
        plausible, duration = _playback_plausible(conn, s, uid, event, str(body.get("presented", "audio")))
        played = body.get("played_ms") if isinstance(body.get("played_ms"), (int, float)) else None
        return ok(DialogueManager(conn).playback_event(sid, uid, event, plausible, played, duration))
    except KeyError:
        return ok({"error": "unknown session"}, 404)
    finally:
        conn.close()


def resume(request: Request):
    """Browser refresh or reconnect during a call."""
    conn = get_conn()
    try:
        return ok(DialogueManager(conn).resume(request.path_params["session_id"]))
    except KeyError:
        return ok({"error": "unknown session"}, 404)
    finally:
        conn.close()


async def transcribe_check(request: Request):
    """Test-voice panel: recognise one utterance outside any call. Nothing is stored."""
    provider = voice.get_provider()
    if provider is None:
        return ok({"error": "local voice provider unavailable", "status": voice.provider_status()}, 503)
    lang = request.query_params.get("lang", "hi")
    try:
        heard = await run_in_threadpool(provider.transcribe, await request.body(), lang if lang in config.SUPPORTED_LANGUAGES else "hi")
    except (ValueError, EOFError) as exc:
        return ok({"error": f"bad audio: {exc}"}, 400)
    except Exception as exc:  # noqa: BLE001
        return _voice_failure("speech recognition", exc)
    return ok({"heard": heard, "stored": False})


def _handoffs(conn, where: str = "1=1", params: tuple = ()) -> list[dict]:
    out = []
    for r in conn.execute(f"SELECT * FROM handoffs WHERE {where} ORDER BY id DESC", params):
        row = dict(r)
        row["details"] = json.loads(row.pop("details_json")) if row.get("details_json") else None
        out.append(row)
    return out


def hangup(request: Request):
    conn = get_conn()
    try:
        return ok(DialogueManager(conn).hangup(request.path_params["session_id"], reason="disconnected"))
    except KeyError:
        return ok({"error": "unknown session"}, 404)
    finally:
        conn.close()


def call_detail(request: Request):
    conn = get_conn()
    try:
        try:
            return ok(_call_detail(conn, request.path_params["session_id"]))
        except KeyError:
            return ok({"error": "unknown session"}, 404)
    finally:
        conn.close()


def state(request: Request):
    conn = get_conn()
    try:
        return ok({
            "now": clock.iso(clock.get_now(conn)),
            "orders": [json.loads(r["payload_json"]) for r in conn.execute("SELECT payload_json FROM orders ORDER BY confirmed_at DESC")],
            "callbacks": _rows(conn, "SELECT * FROM callbacks ORDER BY id DESC"),
            "handoffs": _handoffs(conn),
            "unmet_demand": actions.unmet_demand_summary(conn),
            "opt_outs": _rows(conn, "SELECT * FROM opt_outs"),
            "demand_signals": _rows(conn, "SELECT * FROM demand_signals ORDER BY id DESC"),
            "sessions": _rows(conn, "SELECT session_id, retailer_id, started_at, ended_at, outcome, language, channel FROM call_sessions ORDER BY started_at DESC LIMIT 30"),
        })
    finally:
        conn.close()


def order_json(request: Request):
    conn = get_conn()
    try:
        row = conn.execute("SELECT payload_json FROM orders WHERE order_id = ?", (request.path_params["order_id"],)).fetchone()
        return ok(json.loads(row["payload_json"])) if row else ok({"error": "unknown order"}, 404)
    finally:
        conn.close()


async def admin_stock(request: Request):
    """Evaluator tool: change the simulated distributor stock (e.g. to show 'stock changed before commit')."""
    body = await request.json()
    conn = get_conn()
    try:
        units = int(body["available_units"])
        if units < 0:
            return ok({"error": "stock cannot be negative"}, 400)
        cur = conn.execute("UPDATE inventory SET available_units = ?, stock_status = ? WHERE distributor_id = ? AND sku_id = ?",
                           (units, orders._stock_label(units), body["distributor_id"], body["sku_id"]))
        return ok({"updated": cur.rowcount, "distributor_id": body["distributor_id"], "sku_id": body["sku_id"], "available_units": units})
    except (KeyError, ValueError) as exc:
        return ok({"error": f"bad request: {exc}"}, 400)
    finally:
        conn.close()


def inventory(request: Request):
    conn = get_conn()
    try:
        return ok({"inventory": _rows(conn, "SELECT i.*, p.product_name, p.pack_size FROM inventory i JOIN products p USING (sku_id) WHERE distributor_id = ? ORDER BY sku_id",
                                      (request.path_params["distributor_id"],))})
    finally:
        conn.close()


routes = [
    Route("/", index),
    Route("/api/health", health),
    Route("/api/retailers", retailers),
    Route("/api/retailers/{retailer_id}", retailer_detail),
    Route("/api/clock", set_clock, methods=["POST"]),
    Route("/api/reset", reset, methods=["POST"]),
    Route("/api/calls", start_call, methods=["POST"]),
    Route("/api/calls/{session_id}", call_detail),
    Route("/api/calls/{session_id}/turn", turn, methods=["POST"]),
    Route("/api/calls/{session_id}/audio", audio_turn, methods=["POST"]),
    Route("/api/calls/{session_id}/hangup", hangup, methods=["POST"]),
    Route("/api/calls/{session_id}/playback", playback, methods=["POST"]),
    Route("/api/calls/{session_id}/resume", resume, methods=["POST"]),
    Route("/api/calls/{session_id}/utterances/{utterance_id:int}/audio", utterance_audio),
    Route("/api/voice/transcribe", transcribe_check, methods=["POST"]),
    Route("/api/voice/diagnostics", voice_diagnostics),
    Route("/api/export", export),
    Route("/api/tts", tts),
    Route("/api/state", state),
    Route("/api/orders/{order_id}", order_json),
    Route("/api/inventory/{distributor_id}", inventory),
    Route("/api/admin/stock", admin_stock, methods=["POST"]),
    Mount("/static", StaticFiles(directory=str(STATIC)), name="static"),
]
app = Starlette(routes=routes)


def main() -> None:
    import uvicorn
    uvicorn.run(app, host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8000")), log_level="warning")


if __name__ == "__main__":
    main()
