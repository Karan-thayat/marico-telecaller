"""Conversation policy: a small state machine that turns a typed ParsedTurn into backend actions and one short reply.

The policy owns the flow (verify -> permission -> discovery -> ordering -> cross-sell -> read-back -> confirm).
It asks at most one question per turn; the open question is always `session.pending`, so it can be re-asked after an
interruption, a reconnect or a language switch without losing the basket.

Turn safety (round 2):
  * one turn at a time per call (lock) and idempotent submission (`client_turn_id`);
  * a turn that answers an older agent utterance (`in_reply_to`) is rejected as stale;
  * voice audio that is mostly the agent's own sentence is discarded as echo;
  * a barge-in marks the interrupted utterance; an interrupted read-back can never be confirmed.
"""
from __future__ import annotations

import re

import json
import sqlite3
import threading
import traceback
from contextlib import contextmanager

from . import actions, catalog, clock, config, eligibility, lexicon, nlg, orders, recommend, session as sessions, trail
from .eligibility import Eligibility
from .nlu import ItemMention, NLU, ParsedTurn, make_nlu
from .session import Session

_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


@contextmanager
def session_lock(session_id: str):
    """Serialise turns for one call inside this process (the prototype is single-node)."""
    with _LOCKS_GUARD:
        lock = _LOCKS.setdefault(session_id, threading.Lock())
    with lock:
        yield


class CallBlocked(Exception):
    def __init__(self, eligibility_result: Eligibility):
        super().__init__(eligibility_result.blocked_by or "blocked")
        self.eligibility = eligibility_result


class DialogueManager:
    def __init__(self, conn: sqlite3.Connection, nlu: NLU | None = None, naturaliser=None):
        self.conn = conn
        self.nlu = nlu or make_nlu()
        if naturaliser is None and config.LLM_REPLY_MODE == "naturalise" and self.nlu.name == "anthropic":
            from .nlu.llm import naturalise as naturaliser
        self.naturaliser = naturaliser
        self.products = catalog.load_products(conn)
        self.vocab = catalog.vocabulary(self.products)
        self._readback_hash: str | None = None
        self._budget_changed = False

    # ------------------------------------------------------------------------------------------------------ public API
    def start_call(self, retailer_id: str, channel: str = "text", demo_override: bool = False) -> dict:
        elig = eligibility.evaluate(self.conn, retailer_id, demo_override=demo_override)
        if not elig.eligible:
            raise CallBlocked(elig)
        prof = recommend.retailer_profile(self.conn, retailer_id)
        lang = config.LANGUAGE_NAME_TO_CODE.get(prof["preferred_language"])
        s = Session(session_id=sessions.new_session_id(), retailer_id=retailer_id, distributor_id=prof["distributor_id"],
                    language=lang or "en", preferred_language=prof["preferred_language"], channel=channel,
                    phase="verify" if lang else "lang_permission")
        sessions.create(self.conn, s)
        eligibility.record_attempt(self.conn, retailer_id, "connected", s.session_id)
        trail.log(self.conn, s, "call_started", f"Simulated call to {retailer_id} started; eligibility: {'; '.join(elig.reasons) or 'eligible'}",
                  distributor_id=s.distributor_id, channel=channel, overridden=elig.overridden)
        if elig.callback_due:
            self.conn.execute("UPDATE callbacks SET status = 'attempted' WHERE retailer_id = ? AND status = 'scheduled'", (retailer_id,))
        if lang:
            text = nlg.say("open_verify", s.language, name=prof["name"], city=prof["city"])
        else:
            text = nlg.say("lang_permission", "en", language=prof["preferred_language"])
        return self._finish(s, [text], eligibility_info=elig.as_dict())

    def handle_turn(self, session_id: str, text: str, meta: dict | None = None) -> dict:
        with session_lock(session_id):
            return self._handle_turn(session_id, text, dict(meta or {}))

    def _handle_turn(self, session_id: str, text: str, meta: dict) -> dict:
        client_turn_id = meta.get("client_turn_id")
        if client_turn_id:
            seen = self.conn.execute("SELECT response_json FROM turn_requests WHERE session_id = ? AND client_turn_id = ?", (session_id, client_turn_id)).fetchone()
            if seen is not None:                                   # duplicate submission: nothing is processed twice
                result = json.loads(seen["response_json"])
                result["duplicate"] = True
                trail.log(self.conn, session_id, "duplicate_turn_ignored", f"Turn {client_turn_id} was submitted again; stored response returned")
                return result
        s = sessions.load(self.conn, session_id)
        if s.phase == "closed":
            return self._result(s, "", [])

        def finish_quietly(flag: str) -> dict:
            sessions.save(self.conn, s)
            result = self._result(s, "", [])
            result[flag] = True
            self._remember(session_id, client_turn_id, result)
            return result

        in_reply_to = meta.get("in_reply_to")
        if in_reply_to is not None and int(in_reply_to) != s.last_agent_tid:
            sessions.add_transcript(self.conn, s.session_id, "system", f"Discarded a delayed retailer turn (answering utterance {in_reply_to}, current is {s.last_agent_tid}): {text!r}")
            trail.log(self.conn, s, "stale_turn_rejected", "A delayed retailer turn was discarded; it answered an earlier agent utterance",
                      in_reply_to=in_reply_to, current_utterance=s.last_agent_tid)
            return finish_quietly("stale")
        is_voice = str(meta.get("source", "")).startswith("voice")
        barge_in = bool(meta.get("barge_in"))
        if is_voice and (text or "").strip() and lexicon.echo_like(text, s.last_agent_text, barge_in, s.language):
            sessions.add_transcript(self.conn, s.session_id, "system", f"Discarded microphone audio that matched the agent's own speech: {text!r}")
            trail.log(self.conn, s, "echo_discarded", "Microphone audio matched the agent's own sentence and was not treated as the retailer", heard=text)
            return finish_quietly("echo")
        if barge_in:
            interrupted = int(meta.get("interrupted_utterance") or s.last_agent_tid)
            status = actions.record_playback(self.conn, s, interrupted, "interrupted", played_ms=meta.get("played_ms"), duration_ms=meta.get("duration_ms"))
            trail.log(self.conn, s, "agent_interrupted", f"Retailer started speaking while utterance {interrupted} was playing; playback stopped", playback_status=status, played_ms=meta.get("played_ms"))

        tid = sessions.add_transcript(self.conn, s.session_id, "retailer", text or "", meta.get("lang_hint"), meta or None)
        s.turn += 1
        try:
            confidence = meta.get("stt_confidence")
            if not (text or "").strip() or (confidence is not None and confidence < 0.45):
                parts = [nlg.say("unclear_audio", s.language)]          # never act on speech we could not hear
            else:
                parsed = self.nlu.parse(text, clock.get_now(self.conn), self.vocab,
                                        {"pending": (s.pending or {}).get("type"), "phase": s.phase, "language": s.language,
                                         "basket": [self.products[k].product_name + " " + self.products[k].pack_size for k in s.basket],
                                         "agent_said": s.last_agent_text})
                self._note_provider(s, tid, parsed, meta)
                parts = self._route(s, parsed, tid, meta)
        except Exception as exc:  # noqa: BLE001 - a tool failure must never turn into an invented answer
            actions._log(self.conn, s.session_id, "error", {"text": text}, {"error": f"{type(exc).__name__}: {exc}", "trace": traceback.format_exc()[-800:]})
            try:
                actions.create_handoff(self.conn, s, "system_error", f"Tool failure during call: {type(exc).__name__}: {exc}", "high")
            except Exception:  # noqa: BLE001
                pass
            parts = [nlg.say("system_error", s.language)]
        result = self._finish(s, parts)
        unclear = {nlg.say(key, s.language) for key in ("unclear", "unclear_audio", "escalate_offer")}
        result["not_understood"] = any(part in unclear for part in parts)       # lets the client spot a microphone that hears noise
        self._remember(session_id, client_turn_id, result)
        return result

    def playback_event(self, session_id: str, utterance_id: int, event: str, plausible: bool = True,
                       played_ms: int | None = None, duration_ms: int | None = None) -> dict:
        """Client report about agent audio. It can make a read-back confirmable; it never confirms anything."""
        with session_lock(session_id):
            s = sessions.load(self.conn, session_id)
            status = "call_closed" if s.phase == "closed" else actions.record_playback(self.conn, s, utterance_id, event, plausible, played_ms, duration_ms)
            sessions.save(self.conn, s)
            result = self._result(s, "", [])
            result["playback_status"] = status
            return result

    def resume(self, session_id: str) -> dict:
        """Browser refresh or reconnect: nothing said before is assumed heard. The open question is asked again."""
        with session_lock(session_id):
            s = sessions.load(self.conn, session_id)
            if s.phase == "closed":
                return self._result(s, "", [])
            sessions.add_transcript(self.conn, s.session_id, "system", "Client reconnected; the open question is repeated.")
            trail.log(self.conn, s, "client_reconnected", "Client reconnected; any read-back in progress is treated as not heard")
            if s.phase == "confirm":
                actions.invalidate_readback(self.conn, s, "client reconnected during or after the read-back")
            return self._finish(s, [self._ask(s)])

    def hangup(self, session_id: str, reason: str = "disconnected") -> dict:
        """Disconnect at any point. A draft that was not confirmed never becomes an order."""
        with session_lock(session_id):
            s = sessions.load(self.conn, session_id)
            if s.phase != "closed":
                note = f"Call ended ({reason}) before confirmation; draft v{s.basket_version} with {len(s.basket)} line(s) was NOT ordered." if s.basket else f"Call ended ({reason})."
                sessions.add_transcript(self.conn, s.session_id, "system", note)
                self._close(s, "disconnected")
                sessions.save(self.conn, s)
            return self._result(s, "", [])

    # --------------------------------------------------------------------------------------------------------- plumbing
    def _remember(self, session_id: str, client_turn_id: str | None, result: dict) -> None:
        if client_turn_id:
            self.conn.execute("INSERT OR IGNORE INTO turn_requests(session_id, client_turn_id, response_json, created_at) VALUES (?,?,?,?)",
                              (session_id, client_turn_id, json.dumps(result, ensure_ascii=False, default=str), clock.iso(clock.get_now(self.conn))))

    def _note_provider(self, s: Session, tid: int, parsed: ParsedTurn, meta: dict) -> None:
        """Record which parser actually handled the turn, and why a requested provider was not used."""
        s.nlu_last = {"requested": self.nlu.name, "used": parsed.parser, "fallback_reason": parsed.fallback_reason}
        record = {**meta, "nlu": s.nlu_last}
        if getattr(self.nlu, "model", None):
            record["nlu_model"] = self.nlu.model
        self.conn.execute("UPDATE transcript SET meta_json = ? WHERE id = ?", (json.dumps(record, ensure_ascii=False, default=str), tid))
        if parsed.fallback_reason:
            trail.log(self.conn, s, "nlu_fallback", f"Requested parser '{self.nlu.name}' was not used for this turn ({parsed.fallback_reason}); rule parser answered", **s.nlu_last)

    def _finish(self, s: Session, parts: list[str], **extra) -> dict:
        reply = " ".join(p for p in parts if p).strip()
        # Optional LLM rewording, never for read-backs, confirmations, outcomes or number-critical offers.
        locked = bool(self._readback_hash) or s.phase in ("confirm", "closed") or (s.pending or {}).get("type") in _NUMBER_CRITICAL
        if reply and self.naturaliser is not None and not locked:
            reworded, status = self.naturaliser(reply, s.language)
            trail.log(self.conn, s, "reply_wording", f"Reply wording: {status}", template=reply)
            reply = reworded
        tid = sessions.add_transcript(self.conn, s.session_id, "agent", reply, s.language) if reply else None
        if tid is not None:
            s.last_agent_tid, s.last_agent_text = tid, reply
        if self._readback_hash and tid is not None and s.phase == "confirm":
            actions.mark_readback(self.conn, s, tid, self._readback_hash)      # generated; delivery is tracked separately
        self._readback_hash = None
        sessions.save(self.conn, s)
        return self._result(s, reply, parts, **extra)

    def _result(self, s: Session, reply: str, parts: list[str], **extra) -> dict:
        basket = actions.price_basket(self.conn, s)
        rb = s.readback
        current = bool(rb and rb["version"] == s.basket_version)
        return {"session_id": s.session_id, "reply": reply, "language": s.language, "phase": s.phase, "ended": s.phase == "closed",
                "outcome": s.outcome, "pending": (s.pending or {}).get("type"), "verified": s.verified,
                "utterance_id": s.last_agent_tid if reply else None, "last_agent_utterance": s.last_agent_tid,
                "is_readback": bool(reply and current and rb["transcript_id"] == s.last_agent_tid),
                "basket": basket.model_dump(), "basket_total": orders.rupees(basket.total_paise),
                "readback_valid": bool(current and rb.get("delivered")),
                "readback": {"utterance_id": rb["transcript_id"], "version": rb["version"], "delivered": bool(rb.get("delivered")), "delivery": rb.get("delivery"),
                             "current": current} if rb else None,
                "budget": actions.budget_state(self.conn, s), "nlu": s.nlu_last or {"requested": self.nlu.name, "used": None, "fallback_reason": None},
                "order": orders.existing_order(self.conn, s.session_id), **extra}

    def _close(self, s: Session, outcome: str) -> None:
        s.phase, s.outcome, s.pending, s.todo = "closed", outcome, None, []
        trail.log(self.conn, s, "call_ended", f"Call ended: {outcome}" + ("" if s.order_id else "; no order saved"), outcome=outcome, order_id=s.order_id)

    def _p(self, sku: str) -> catalog.Product:
        return self.products[sku]

    def _name(self, s: Session, sku: str) -> str:
        return nlg.product_text(self._p(sku), s.language)

    def _qty(self, s: Session, sku: str, qty: int) -> str:
        return nlg.qty_text(self._p(sku), qty, s.language)

    def _history(self, s: Session) -> dict[str, recommend.HistoryItem]:
        return {h.sku_id: h for h in actions.purchase_history(self.conn, s)} if s.verified else {}

    def _set_focus(self, s: Session, sku: str) -> None:
        p = self._p(sku)
        s.focus_sku, s.focus = sku, sorted(p.brand_tokens | p.variant_tokens)

    # ---------------------------------------------------------------------------------------------------------- routing
    def _language_target(self, s: Session, p: ParsedTurn, meta: dict) -> str | None:
        if p.switch_to:
            return p.switch_to if p.switch_to in config.SUPPORTED_LANGUAGES else None
        tokens = len(lexicon.tokenize(p.text))
        if tokens < 3:
            return None                       # "ok", "yes", "confirm" alone never switch the language
        if p.language == "hinglish" and str(meta.get("source", "")).startswith("voice") and s.language != "en":
            return None                       # a recogniser never writes Hinglish: Latin letters in a Hindi or Marathi call are noise, not a switch
        target = {"en": "en", "hi": "hi", "hinglish": "hi", "mr": "mr"}.get(p.language)
        if target is None and meta.get("lang_hint") in config.SUPPORTED_LANGUAGES and p.language == "unknown":
            target = meta["lang_hint"]
        return target if target in config.SUPPORTED_LANGUAGES else None

    def _route(self, s: Session, p: ParsedTurn, tid: int, meta: dict) -> list[str]:
        parts: list[str] = []
        if p.has("opt_out"):
            return self._opt_out(s, p)
        if s.phase == "lang_permission":
            return self._lang_permission(s, p)
        target = self._language_target(s, p, meta)
        if s.phase == "confirm" and not p.switch_to and p.yes != "none" and not p.has("order_items", "change_quantity", "remove_item", "ask_price", "ask_stock"):
            target = None                     # a plain yes/no in another language answers the read-back; it is not a request to switch
        switched = bool(target and target != s.language)
        if switched:
            trail.log(self.conn, s, "language_switched", f"Reply language changed {s.language} -> {target}; basket, open question, budget and verification kept")
            s.language = target                                   # basket, pending question and context are untouched
            parts.append(nlg.say("switch", s.language))
            if s.phase == "confirm":                              # the order must be heard in full in the new language
                actions.invalidate_readback(self.conn, s, "language changed before confirmation")
        if (s.pending or {}).get("type") in ("callback_time", "callback_consent", "decline_callback"):
            return parts + self._callback_followup(s, p)
        if s.phase == "verify":
            done, more = self._verify(s, p)
            parts += more
            if done:
                return parts
        if p.has("human_request"):
            return parts + self._human(s, p)
        if p.has("override_request"):
            trail.log(self.conn, s, "rule_override_refused", "Retailer asked to skip a rule (stock, price or confirmation); request refused, rules unchanged", retailer_words=p.text)
            parts.append(nlg.say("override_refused", s.language))
        if p.has("complaint"):
            parts += self._complaint(s, p)
            if not p.has("order_items", "change_quantity", "remove_item"):
                return parts + self._after_interruption(s, after_complaint=True)
        if p.has("competitor_signal"):
            actions.record_demand_signal(self.conn, s, "competitor_promotion", p.text)
            parts.append(nlg.say("competitor_ack", s.language))
        ptype = (s.pending or {}).get("type")
        # At the read-back the retailer's words are judged for meaning, not for a positive keyword: negation, conditions,
        # deferral and time are resolved first (lexicon.confirmation_decision). Only verdict "confirm" can reach the order.
        decision = lexicon.confirmation_decision(p.text, s.language) if ptype == "order_confirm" else None
        confirming_yes = decision is not None and decision.verdict == "confirm"
        asked_for_a_call = p.has("callback_request") and lexicon.contains(lexicon.canon_tokens(p.text), _CALL_WORDS)
        if decision is not None and decision.verdict == "defer" and not asked_for_a_call and not p.has("order_items", "change_quantity", "remove_item", "cancel_order"):
            return parts + self._confirm_deferred(s, p, decision)
        # "abhi nahi" while an offer is open is a no to the offer, not a request to be called back.
        busy_now = p.has("busy") and not p.has("order_items") and (s.phase in ("verify", "permission", "discovery") or p.time is not None)
        if (p.has("callback_request") or busy_now) and not confirming_yes:
            return parts + self._callback(s, p)
        mutating = p.has("order_items", "change_quantity", "remove_item")
        if p.has("discount_request"):
            if not self.conn.execute("SELECT 1 FROM handoffs WHERE session_id = ? AND kind = 'pricing_request'", (s.session_id,)).fetchone():
                actions.create_handoff(self.conn, s, "pricing_request", f"Retailer asked for a discount/scheme: {p.text!r}. None was offered.", "low")
            if not p.has("override_request"):
                parts.append(nlg.say("discount", s.language))
            if not mutating and not p.has("ask_price", "ask_stock", "ask_catalogue"):
                return parts + self._after_interruption(s)
        elif p.has("override_request") and not mutating and not p.has("ask_price", "ask_stock", "ask_catalogue"):
            return parts + self._after_interruption(s)
        if p.has("budget"):
            parts += self._budget(s, p)
        only_repeat = p.has("repeat") and not p.items and not p.numbers and p.yes == "none"
        if only_repeat and s.last_agent_text:
            if s.phase == "confirm":
                actions.invalidate_readback(self.conn, s, "retailer asked for the order to be repeated")
                return parts + [self._readback(s)]
            return parts + [self._ask(s)]
        if switched and p.has("switch_language") and not p.items and not p.numbers:
            return parts + self._after_interruption(s)
        if s.phase == "permission":
            done, more = self._permission(s, p)
            parts += more
            if done:
                return parts
        return parts + self._ordering(s, p, tid)

    # ----------------------------------------------------------------------------------------------- opening and exits
    def _lang_permission(self, s: Session, p: ParsedTurn) -> list[str]:
        prof = recommend.retailer_profile(self.conn, s.retailer_id)
        choice = p.switch_to
        if choice is None and p.yes in ("strong", "weak") and not p.has("human_request"):
            choice = "en"
        if choice in config.SUPPORTED_LANGUAGES and not p.has("human_request"):
            s.language, s.phase = choice, "verify"
            trail.log(self.conn, s, "language_agreed", f"Retailer (prefers {prof['preferred_language']}) agreed to continue in {choice}")
            return [nlg.say("verify_named", s.language, name=prof["name"], city=prof["city"])]
        s.retries += 1
        if p.yes == "negative" or p.has("human_request", "busy", "wrong_person") or s.retries >= 2:
            actions.create_handoff(self.conn, s, "language_support",
                                   f"Retailer prefers {prof['preferred_language']}; the assistant does not speak it. Call back in {prof['preferred_language']}.", "normal")
            self._close(s, "handoff")
            return [nlg.say("lang_handoff", "en", language=prof["preferred_language"])]
        return [nlg.say("lang_permission", "en", language=prof["preferred_language"])]

    def _verify(self, s: Session, p: ParsedTurn) -> tuple[bool, list[str]]:
        """Returns (turn_finished, parts). Nothing about purchases is said before `verified` is set."""
        prof = recommend.retailer_profile(self.conn, s.retailer_id)
        name_tokens = {t for t in lexicon.canon_tokens(prof["name"]) if len(t) >= 4}
        said_name = len(name_tokens & set(lexicon.canon_tokens(p.text))) >= 1
        callbackish = p.has("busy", "callback_request")
        if p.has("wrong_person") or (p.yes == "negative" and not callbackish and not said_name):
            actions.create_handoff(self.conn, s, "contact_verification", "Person answering said this is not the named retailer. Verify the contact record.", "low")
            self._close(s, "wrong_recipient")
            return True, [nlg.say("wrong_person", s.language)]
        if callbackish:
            return True, self._callback(s, p)                      # scheduling a callback discloses nothing
        if p.yes in ("strong", "weak") or p.has("go_ahead") or said_name or p.has("order_items", "shelf_low", "ask_recommendation"):
            s.verified, s.retries = True, 0
            trail.log(self.conn, s, "retailer_verified", f"Person answering confirmed they are {prof['name']}; purchase history unlocked", retailer_words=p.text)
            if p.has("order_items", "shelf_low", "ask_recommendation", "complaint", "human_request", "discount_request", "not_interested", "shelf_ok", "budget"):
                s.phase = "discovery"
                return False, []                                   # they went straight to business: carry on in this turn
            if p.has("go_ahead"):
                s.phase = "discovery"
                return True, [nlg.say("discovery", s.language)]
            s.phase = "permission"
            return True, [nlg.say("ask_time", s.language)]
        s.retries += 1
        if s.retries > config.MAX_CLARIFICATION_RETRIES:
            self._close(s, "unverified")
            return True, [nlg.say("verify_fail", s.language)]
        return True, [nlg.say("verify_retry", s.language, name=prof["name"])]

    def _permission(self, s: Session, p: ParsedTurn) -> tuple[bool, list[str]]:
        if p.has("order_items", "shelf_low", "ask_recommendation", "not_interested", "shelf_ok", "ask_price", "ask_stock", "ask_catalogue", "budget"):
            s.phase = "discovery"
            return False, []
        if p.yes == "negative":
            s.pending = {"type": "callback_time"}
            return True, [nlg.say("callback_ask_time", s.language)]
        if p.yes in ("strong", "weak") or p.has("go_ahead"):
            s.phase = "discovery"
            return True, [nlg.say("discovery", s.language)]
        s.retries += 1
        return True, [nlg.say("ask_time", s.language)]

    def _opt_out(self, s: Session, p: ParsedTurn) -> list[str]:
        actions.record_opt_out(self.conn, s, p.text)
        self._close(s, "opted_out")
        return [nlg.say("opt_out", s.language)]

    def _human(self, s: Session, p: ParsedTurn) -> list[str]:
        when = clock.iso(p.time.at) if p.time is not None and p.time.at is not None else None
        actions.create_handoff(self.conn, s, "human_request", f"Retailer asked to speak to a sales representative: {p.text!r}.", "high", callback_preference=when)
        parts = [nlg.say("human", s.language)]
        if s.basket:
            parts.insert(0, nlg.say("human_draft", s.language))
        self._close(s, "handoff")
        return parts

    def _complaint(self, s: Session, p: ParsedTurn) -> list[str]:
        actions.create_handoff(self.conn, s, "complaint", f"Retailer complaint (verbatim): {p.text!r}", "high")
        s.complaint_logged = True
        return [nlg.say("complaint_ack", s.language)]

    def _after_interruption(self, s: Session, after_complaint: bool = False) -> list[str]:
        """Return to whatever was open before a complaint, discount ask or language switch."""
        if after_complaint and not s.basket and s.pending is None and s.phase in ("discovery", "permission", "verify"):
            s.phase = "discovery"
            s.pending = {"type": "new_order_after_complaint"}
        return [self._ask(s)]

    # ------------------------------------------------------------------------------------------------------- callbacks
    def _in_hours(self, at) -> bool:
        return eligibility._hhmm(config.GLOBAL_CALL_START) <= at.time() < eligibility._hhmm(config.GLOBAL_CALL_END)

    def _schedule(self, s: Session, at, source: str) -> list[str]:
        now = clock.get_now(self.conn)
        actions.create_callback(self.conn, s, source, at, consent=True)
        self._close(s, "callback_scheduled")
        return [nlg.say("callback_set", s.language, when=nlg.when_text(at, now, s.language))]

    def _confirm_deferred(self, s: Session, p: ParsedTurn, decision) -> list[str]:
        """"I'll confirm tomorrow": nothing is ordered and nothing is scheduled. The retailer is asked whether they want a call."""
        trail.log(self.conn, s, "confirmation_deferred", f"Retailer did not confirm now ({decision.reason}); no order created, the draft stays a draft, no callback without consent",
                  retailer_words=p.text)
        actions.invalidate_readback(self.conn, s, "confirmation deferred by the retailer")     # a later yes needs a fresh complete read-back
        t = p.time
        if t is not None and t.at is not None and self._in_hours(t.at):
            s.pending = {"type": "callback_consent", "at": clock.iso(t.at), "source": p.text, "from_confirm": True}
            return [nlg.say("confirm_deferred", s.language), nlg.say("callback_propose", s.language, when=nlg.when_text(t.at, clock.get_now(self.conn), s.language))]
        s.pending = {"type": "decline_callback", "from_confirm": True}
        return [nlg.say("confirm_deferred", s.language), nlg.say("defer_offer_callback", s.language)]

    def _callback(self, s: Session, p: ParsedTurn) -> list[str]:
        now = clock.get_now(self.conn)
        t = p.time
        if t is not None and t.at is not None:
            if not self._in_hours(t.at):
                s.pending = {"type": "callback_time"}
                return [nlg.say("callback_hours", s.language)]
            if t.explicit_clock:                                   # the retailer named the time: that is the consent
                return self._schedule(s, t.at, p.text)
            s.pending = {"type": "callback_consent", "at": clock.iso(t.at), "source": p.text}
            return [nlg.say("callback_propose", s.language, when=nlg.when_text(t.at, now, s.language))]
        s.pending = {"type": "callback_time"}
        return [nlg.say("callback_ask_time", s.language)]

    def _callback_followup(self, s: Session, p: ParsedTurn) -> list[str]:
        ptype = s.pending["type"]
        deferred = bool(s.pending.get("from_confirm"))                      # the callback question followed "I'll confirm later"
        if deferred and s.basket and self._wants_to_confirm_now(p.text, s.language):
            # Changed their mind in the same call. This sentence does not place the order: the whole order is read again first.
            trail.log(self.conn, s, "confirmation_reopened", "Retailer asked to confirm now after deferring; a fresh complete read-back is required", retailer_words=p.text)
            s.pending, s.phase = None, "confirm"
            return [nlg.say("readback_again", s.language), self._readback(s)]
        if p.time is not None and p.time.at is not None and not (deferred and p.yes == "negative"):
            return self._callback(s, p)
        if ptype == "callback_consent":
            if p.yes in ("strong", "weak") and (not deferred or lexicon.confirmation_decision(p.text, s.language).verdict not in ("decline", "defer")):
                return self._schedule(s, clock.parse_local(s.pending["at"]), s.pending.get("source", ""))
            if deferred:                                                    # no consent: nothing is scheduled
                self._close(s, "confirmation_deferred")
                return [nlg.say("deferred_close", s.language)]
            s.pending = {"type": "callback_time"}
            return [nlg.say("callback_ask_time", s.language)]
        if ptype == "decline_callback":
            if p.yes in ("strong", "weak") or p.has("callback_request"):
                s.pending = {"type": "callback_time"}
                return [nlg.say("callback_ask_time", s.language)]
            self._close(s, "confirmation_deferred" if deferred else "declined")
            return [nlg.say("deferred_close" if deferred else "decline_close", s.language)]
        if p.yes == "negative" or p.has("not_interested"):
            self._close(s, "declined")
            return [nlg.say("callback_none", s.language)]
        s.retries += 1
        if s.retries > config.MAX_CLARIFICATION_RETRIES:
            self._close(s, "declined")
            return [nlg.say("callback_none", s.language)]
        return [nlg.say("callback_ask_time", s.language)]

    @staticmethod
    def _wants_to_confirm_now(text: str, language: str) -> bool:
        """After a deferral: "no no, confirm it now". A leading "no" answers the callback question and is set aside."""
        clauses = [c for c in re.split(r"[,;.!।]+", text) if lexicon.canon_tokens(c)]
        while clauses and all((t,) in lexicon.NEGATION for t in lexicon.canon_tokens(clauses[0])):
            clauses.pop(0)
        rest = ", ".join(clauses)
        raw = {t.lower() for t in lexicon.tokenize(rest)}
        explicit = bool(raw & lexicon._CONFIRM_WORDS) or bool(raw & lexicon._PRESENT)
        return bool(rest) and explicit and lexicon.confirmation_decision(rest, language).verdict == "confirm"

    def _decline(self, s: Session, p: ParsedTurn) -> list[str]:
        if p.has("shelf_ok"):
            actions.record_demand_signal(self.conn, s, "retailer_stocked_up", p.text)
        s.pending = {"type": "decline_callback"}
        return [nlg.say("decline_offer_callback", s.language)]

    # ---------------------------------------------------------------------------------------------------------- budget
    def _money(self, paise: int) -> str:
        return nlg.money(paise)

    def _budget(self, s: Session, p: ParsedTurn) -> list[str]:
        """The retailer stated, changed or dropped a budget. Nothing in the basket is changed here."""
        self._budget_changed = True
        if p.budget_clear and p.amount_paise is None:
            s.budget_paise, s.budget_kind = None, None
            trail.log(self.conn, s, "budget_cleared", "Retailer removed the budget limit")
            return [nlg.say("budget_cleared", s.language)]
        had = s.budget_paise is not None
        s.budget_paise = p.amount_paise
        s.budget_kind = p.budget_kind or (s.budget_kind if had and s.budget_kind else "unclear")
        trail.log(self.conn, s, "budget_set", f"Retailer stated a budget of {self._money(s.budget_paise)} rupees ({s.budget_kind})", amount_paise=s.budget_paise, budget_kind=s.budget_kind)
        parts = []
        if s.budget_kind == "strict":
            parts.append(nlg.say("budget_set_strict", s.language, amount=self._money(s.budget_paise)))
        elif s.budget_kind == "preference":
            parts.append(nlg.say("budget_set_soft", s.language, amount=self._money(s.budget_paise)))
        total = actions.price_basket(self.conn, s).total_paise
        if total > s.budget_paise and s.budget_kind != "preference":
            parts.append(nlg.say("budget_now_over", s.language, total=self._money(total), budget=self._money(s.budget_paise), over=self._money(total - s.budget_paise)))
        return parts

    def _budget_enforced(self, s: Session) -> bool:
        return s.budget_paise is not None and s.budget_kind in ("strict", "unclear")

    # ------------------------------------------------------------------------------------------------- asking questions
    def _ask(self, s: Session) -> str:
        """Render the currently open question in the session language."""
        L, pend = s.language, s.pending
        if pend is None:
            if s.phase == "permission":
                return nlg.say("ask_time", L)
            if s.phase == "confirm":
                return self._readback(s)
            if s.phase == "verify":
                prof = recommend.retailer_profile(self.conn, s.retailer_id)
                return nlg.say("verify_named", L, name=prof["name"], city=prof["city"])
            return nlg.say("anything_else", L) if s.basket else nlg.say("discovery", L)
        t = pend["type"]
        sku = pend.get("sku")
        if t == "suggest_qty":
            text = nlg.say("recommend", L, product=self._name(s, sku), last=self._qty(s, sku, pend["last"]), days=pend["days"], qty=self._qty(s, sku, pend["qty"]))
            return text + (" " + nlg.say("recommend_stock_cap", L) if pend.get("capped") == "stock" else "")
        if t == "qty":
            p = self._p(sku)
            unit = nlg.unit_word(p, 2, L)
            last = pend.get("last")
            if pend.get("reason") == "box":
                return nlg.say("box_clarify", L, product=self._name(s, sku), unit=unit, unit_singular=nlg.unit_word(p, 1, L))
            if pend.get("reason") == "more_than_last" and last:
                return nlg.say("more_than_last", L, product=self._name(s, sku), last=self._qty(s, sku, last))
            if pend.get("reason") == "moq":
                return nlg.say("moq", L, product=self._name(s, sku), moq=p.moq_units)
            if last:
                return nlg.say("ask_qty_last", L, product=self._name(s, sku), unit=unit, last=self._qty(s, sku, last))
            return nlg.say("ask_qty", L, product=self._name(s, sku), unit=unit)
        if t == "pack":
            options = [nlg.pack_text(self._p(x), L) for x in pend["skus"]]
            return nlg.say("ask_pack", L, family=nlg.family_text(pend["family"], L), options=nlg.join_options(options, L))
        if t == "product":
            return nlg.say("ask_product", L, options=nlg.join_options([nlg.family_text(f, L) for f in pend["families"][:4]], L))
        if t == "line":
            return nlg.say("which_line", L, options=nlg.join_options([self._name(s, x) for x in pend["skus"]], L))
        if t == "product_open":
            return nlg.say("ask_which_product", L)
        if t == "volume_pack":
            options = [nlg.pack_text(self._p(x), L) for x in pend["skus"]]
            return nlg.say("volume_pack", L, family=nlg.family_text(self._p(pend["skus"][0]).family, L), options=nlg.join_options(options, L))
        if t == "confirm_count":
            return nlg.say("confirm_count", L, product=self._name(s, sku), qty=self._qty(s, sku, pend["qty"]))
        if t == "stock_offer":
            return nlg.say("stock_limit", L, product=self._name(s, sku), available=pend["available"], requested=pend["requested"])
        if t == "budget_offer":
            key = "budget_over_offer" if pend["fit"] else "budget_over_nofit"
            return nlg.say(key, L, product=self._name(s, sku), requested=self._qty(s, sku, pend["requested"]), total=self._money(pend["total"]),
                           budget=self._money(s.budget_paise or 0), over=self._money(pend["over"]), fit=self._qty(s, sku, pend["fit"]) if pend["fit"] else "")
        if t == "budget_kind":
            return nlg.say("budget_kind_q", L, amount=self._money(s.budget_paise or 0))
        if t == "alt_offer":
            return nlg.say("oos_alt", L, alt=self._name(s, sku))
        if t == "cross_sell":
            key = {"history": "cross_history", "trade_up": "cross_trade_up", "hint": "cross_hint"}[pend["kind"]]
            return nlg.say(key, L, product=self._name(s, sku), qty=self._qty(s, sku, pend["qty"]), days=pend.get("days", ""))
        if t == "anything_else":
            return nlg.say("anything_else", L)
        if t == "order_confirm":
            rb = s.readback
            valid = rb and rb["version"] == s.basket_version and rb.get("delivered")
            return nlg.say("confirm_reask", L) if valid else self._readback(s)
        if t == "callback_time":
            return nlg.say("callback_ask_time", L)
        if t == "callback_consent":
            return nlg.say("callback_propose", L, when=nlg.when_text(clock.parse_local(pend["at"]), clock.get_now(self.conn), L))
        if t == "decline_callback":
            return nlg.say("decline_offer_callback", L)
        if t == "new_order_after_complaint":
            return nlg.say("complaint_new_order", L)
        if t == "escalate_offer":
            return nlg.say("escalate_offer", L)
        return nlg.say("anything_else", L)

    def _readback(self, s: Session) -> str:
        """Complete read-back of every line and the total, built from the validated basket (never model-written)."""
        basket = actions.price_basket(self.conn, s)
        lines = "; ".join(f"{self._name(s, l.sku_id)} — {self._qty(s, l.sku_id, l.quantity)}" for l in basket.lines)
        s.phase, s.pending = "confirm", {"type": "order_confirm"}
        self._readback_hash = orders.readback_hash(s.retailer_id, s.distributor_id, basket)
        return nlg.say("readback", s.language, lines=lines, total=nlg.money(basket.total_paise))

    def _continue(self, s: Session) -> list[str]:
        """Decide what to ask next once the current input has been handled."""
        parts: list[str] = []
        while s.pending is None and s.todo and s.phase != "closed":
            mention = ItemMention(**s.todo.pop(0))
            parts += self._handle_mention(s, mention)
        if s.phase == "closed":
            return parts
        if s.pending is None and s.parked:
            parked, s.parked = s.parked, None
            if parked.get("sku") not in s.basket:                            # still unanswered: ask it again
                s.pending = parked
        if s.pending is None and s.budget_kind == "unclear" and s.budget_paise is not None:
            s.pending = {"type": "budget_kind"}                            # one clarification: firm limit or a preference?
        if s.pending is not None:
            if s.pending["type"] == "order_confirm" and self._readback_hash:
                return parts                                               # the read-back was already rendered in this turn
            return parts + [self._ask(s)]
        if s.phase == "confirm":
            if not s.basket:
                s.phase = "ordering"
                return parts + [nlg.say("empty_basket", s.language)]
            return parts + self._wrap_up(s, allow_cross_sell=False)       # an edit after read-back needs a fresh, complete read-back
        if s.basket and s.wrapping:
            return parts + self._wrap_up(s, allow_cross_sell=False)       # the cross-sell is settled: go to the read-back
        if s.basket:
            s.phase, s.pending = "ordering", {"type": "anything_else"}
            return parts + [nlg.say("anything_else", s.language)]
        if parts:                                                            # something was said but nothing is in the basket yet
            s.pending = {"type": "anything_else"}
            return parts + [nlg.say("anything_else", s.language)]
        s.phase = "discovery"
        return [nlg.say("discovery", s.language)]

    def _wrap_up(self, s: Session, allow_cross_sell: bool = True) -> list[str]:
        if not s.basket:
            return self._decline(s, ParsedTurn(text=""))
        s.wrapping = True
        # Stock is rechecked before the read-back so we never read back something that cannot be supplied.
        for sku, qty in list(s.basket.items()):
            check = actions.validate_quantity(self.conn, s.retailer_id, sku, qty)
            if not check.ok:
                actions.basket_remove(self.conn, s, sku)
                s.phase, s.pending, s.wrapping = "ordering", None, False
                return self._stock_problem(s, sku, qty, check, changed=True) + self._continue(s)
        total = actions.price_basket(self.conn, s).total_paise
        if self._budget_enforced(s) and total > s.budget_paise:              # never read back an order that breaks a firm budget
            s.wrapping, s.phase, s.pending = False, "ordering", {"type": "anything_else"}
            return [nlg.say("budget_now_over", s.language, total=self._money(total), budget=self._money(s.budget_paise), over=self._money(total - s.budget_paise))]
        if allow_cross_sell and not s.cross_sell_offered:
            rec = actions.cross_sell(self.conn, s)
            s.cross_sell_offered = True                                   # at most one per call, whether or not one was found
            if rec is not None:
                qty = rec.quantity
                if self._budget_enforced(s):                              # a cross-sell is never forced past the budget
                    qty = min(qty, (s.budget_paise - total) // self._p(rec.sku_id).billing_price_paise)
                if qty >= self._p(rec.sku_id).moq_units:
                    kind = rec.kind if rec.kind != "replenish" else "history"
                    s.pending = {"type": "cross_sell", "sku": rec.sku_id, "qty": int(qty), "kind": kind, "days": rec.facts.get("days_since", "")}
                    s.last_reco = {"sku": rec.sku_id, "qty": int(qty), "kind": kind, "facts": rec.facts, "need_stated": False}
                    self._set_focus(s, rec.sku_id)
                    trail.log(self.conn, s, "cross_sell_offered", f"One cross-sell offered: {rec.sku_id} x {int(qty)} ({kind})", sku_id=rec.sku_id, facts=rec.facts)
                    return [self._ask(s)]
                trail.log(self.conn, s, "cross_sell_skipped", f"Cross-sell {rec.sku_id} not offered: it does not fit the stated budget", sku_id=rec.sku_id)
        return [self._readback(s)]

    # ------------------------------------------------------------------------------------------------------ order flow
    def _ordering(self, s: Session, p: ParsedTurn, tid: int) -> list[str]:
        ptype = (s.pending or {}).get("type")
        mutating = p.has("order_items", "change_quantity", "remove_item")
        asking = p.has("ask_price", "ask_stock", "ask_catalogue")
        if s.phase in ("verify", "permission"):
            s.phase = "discovery"

        if ptype == "order_confirm" and not mutating:
            if p.has("cancel_order", "not_interested"):
                actions.invalidate_readback(self.conn, s, "retailer declined at confirmation")
                s.phase = "ordering"
                return self._decline(s, p)
            if asking or p.has("ask_why"):
                return self._answer_question(s, p) + (self._explain(s) if p.has("ask_why") else []) + [self._ask(s)]
            decision = lexicon.confirmation_decision(p.text, s.language)      # meaning first; a positive keyword alone never confirms
            if decision.verdict == "confirm" and not p.has("budget", "override_request"):
                return self._commit(s, tid, decision)
            if decision.verdict == "decline" or (p.yes == "negative" and decision.verdict != "defer"):
                actions.invalidate_readback(self.conn, s, "retailer said no at confirmation")
                s.phase, s.pending = "ordering", {"type": "anything_else"}
                return [nlg.say("not_placed", s.language)]
            # Not a present, unconditional yes: nothing is created. Ask one yes/no question about placing it now.
            if p.yes == "strong" and decision.verdict != "confirm":         # the parser (rules or a model) claimed a yes: let the backend gate refuse it on record
                actions.record_confirmation(self.conn, s, tid)
            trail.log(self.conn, s, "confirmation_rejected", f"Not accepted as a confirmation: {decision.reason}", verdict=decision.verdict, retailer_words=p.text, transcript_id=tid)
            if decision.verdict == "defer":
                return self._confirm_deferred(s, p, decision)
            rb = s.readback
            heard_in_full = bool(rb and rb["version"] == s.basket_version and rb.get("delivered"))
            if not heard_in_full:                                            # e.g. the language just changed: the order is read again in full
                lead = [nlg.say("delivery_no_promise", s.language)] if decision.verdict == "delivery_unclear" else []
                return lead + [self._readback(s)]
            if decision.verdict == "delivery_unclear":
                return [nlg.say("confirm_delivery_clarify", s.language)]
            if decision.verdict == "conditional":
                return [nlg.say("confirm_clarify", s.language)]
            return [self._ask(s)]                                            # unclear acknowledgment: ask again, create nothing

        if p.has("ask_why") and ptype in ("suggest_qty", "cross_sell", "alt_offer", "stock_offer", "budget_offer") and not p.has("remove_item"):
            return self._explain(s) + [self._ask(s)]                         # "why 8 pieces?" questions the offer; it does not accept it

        if (ptype == "order_confirm" and s.basket and p.has("order_items") and not p.has("change_quantity") and p.numbers
                and all(not (m.keywords or m.pack) for m in p.orders)):
            # A bare quantity in answer to the read-back ("half a dozen") corrects a line of that order. It is never a new
            # product, and with several lines the assistant asks which one.
            p.intents.append("change_quantity")
            p.new_quantity = p.numbers[-1]

        parts: list[str] = []
        handled = False
        answered = self._answer_pending(s, p)
        if answered is not None:
            parts += answered
            handled = True
        else:
            if p.has("remove_item"):
                parts += self._remove(s, p)
                handled = True
            if p.has("change_quantity") and (not any(i.keywords or i.pack for i in p.orders) or self._target_in_basket(s, p)[0]):
                parts += self._change(s, p)                                 # "Parachute 10 nahi 15", "make the first one 12"
                handled = True
            elif p.has("order_items"):
                if ptype == "suggest_qty" and any(i.keywords or i.pack for i in p.orders):
                    s.parked = dict(s.pending)                               # they asked for something else first; come back to this suggestion
                s.wrapping = False if s.phase != "confirm" else s.wrapping
                s.pending = None if ptype in ("anything_else", "order_confirm", "suggest_qty", "cross_sell", "alt_offer", "stock_offer", "budget_offer",
                                              "new_order_after_complaint", "budget_kind") else s.pending
                s.todo = [m.model_dump() for m in self._dedupe_mentions(p.orders)] + s.todo
                handled = True
        if asking:                                                           # a question in the same breath is answered too
            parts += self._answer_question(s, p)
            handled = True
        if p.has("ask_why"):
            parts += self._explain(s)
            handled = True
        if not handled:
            if p.has("shelf_low", "ask_recommendation"):
                parts += self._need(s, p)
            elif p.has("shelf_ok", "not_interested", "cancel_order") and (not s.basket or p.has("cancel_order")):
                return parts + self._decline(s, p)
            elif p.has("done") or (p.has("goodbye") and s.basket and ptype == "anything_else"):
                s.pending = None
                return parts + self._wrap_up(s)
            elif p.has("competitor_signal", "budget", "override_request", "complaint", "discount_request"):
                # Already acknowledged in _route. The "nahi" in "2000 se zyada nahi" or the "kar do" in "budget 2500 kar do"
                # belongs to that statement; it is not an answer to "anything else?".
                pass
            elif ptype == "anything_else" and p.yes == "negative":
                s.pending = None
                return parts + self._wrap_up(s)
            elif ptype == "anything_else" and p.yes in ("strong", "weak"):
                if set(lexicon.canon_tokens(p.text)) <= _BARE_YES:
                    return parts + [nlg.say("tell_more", s.language)]      # a bare "haan" to "anything else?" means there is more
                s.pending = None
                return parts + self._wrap_up(s)                             # "theek hai", "confirm kar do": they are done
            else:
                s.retries += 1
                if s.retries > config.MAX_CLARIFICATION_RETRIES:
                    s.pending = {"type": "escalate_offer", "resume": s.pending}
                    return parts + [nlg.say("escalate_offer", s.language)]
                return parts + [nlg.say("unclear", s.language), self._ask(s)]
        s.retries = 0
        return parts + self._continue(s)

    @staticmethod
    def _dedupe_mentions(items: list[ItemMention]) -> list[ItemMention]:
        """Several statements about the same unnamed product in one breath: an explicit piece count beats a box count."""
        anonymous = [m for m in items if not m.keywords and m.pack is None]
        explicit = [m for m in anonymous if m.unit in ("unit", "dozen") and m.quantity is not None]
        if len(anonymous) > 1 and explicit:
            return [m for m in items if m not in anonymous or m is explicit[-1]]
        return items

    def _turn_quantity(self, p: ParsedTurn) -> tuple[int | None, str | None, str | None]:
        """(quantity, unit, relative) said in this turn, for answering an open quantity question."""
        items = p.orders
        explicit = [i for i in items if i.unit in ("unit", "dozen") and i.quantity is not None]
        m = explicit[-1] if explicit else (items[0] if items else None)   # "1 box mein 12, to 120 piece" -> 120 pieces
        if m is not None:
            qty = m.quantity if m.quantity is not None else (m.numbers[0] if m.numbers else None)
            return qty, m.unit, m.relative
        if p.new_quantity is not None:
            return p.new_quantity, None, None
        return (p.numbers[0] if p.numbers else None), None, None

    def _other_product(self, s: Session, p: ParsedTurn, sku: str | None) -> bool:
        """True when the turn orders a different product than the one the open question is about."""
        for m in p.orders:
            if m.keywords:
                res = catalog.resolve(self.products, set(m.keywords), m.pack)
                if sku is None or sku not in res.skus:
                    return True
            if sku and m.pack and m.pack != self._p(sku).measure and catalog.resolve(self.products, set(self._p(sku).brand_tokens | self._p(sku).variant_tokens), m.pack).status == "resolved":
                return True
        return False

    def _answer_pending(self, s: Session, p: ParsedTurn) -> list[str] | None:
        pend = s.pending
        if pend is None:
            return None
        t, sku = pend["type"], pend.get("sku")
        qty, unit, relative = self._turn_quantity(p)
        yes, no = p.yes in ("strong", "weak"), p.yes == "negative"
        orders_said = p.orders

        if t == "budget_kind":
            tokens = lexicon.canon_tokens(p.text)
            soft = lexicon.contains(tokens, _BUDGET_FLEX)
            firm = lexicon.contains(tokens, _BUDGET_FIRM) or (yes and not soft)     # a bare "no" answers neither half: ask again
            if not (soft or firm):
                if p.has("order_items", "change_quantity", "remove_item", "done") or orders_said:
                    s.budget_kind, s.pending = "strict", None               # not answered: the safe reading is a firm limit
                    return None
                return None
            s.budget_kind, s.pending = ("preference" if soft and not firm else "strict"), None
            trail.log(self.conn, s, "budget_clarified", f"Budget is a {'preference' if s.budget_kind == 'preference' else 'firm limit'}", budget_kind=s.budget_kind)
            key = "budget_set_soft" if s.budget_kind == "preference" else "budget_set_strict"
            return [nlg.say(key, s.language, amount=self._money(s.budget_paise))]

        if t == "budget_offer":
            if p.has("remove_item") or self._other_product(s, p, sku):
                return None
            if self._budget_changed:                                        # they changed or dropped the budget: try the original request again
                s.pending = None
                return self._set_line(s, sku, pend["requested"])
            if qty is not None:
                s.pending = None
                return self._set_line(s, sku, qty)
            if yes and pend["fit"]:
                s.pending = None
                return self._set_line(s, sku, pend["fit"])
            if no or yes or p.has("done", "not_interested"):
                s.pending = None
                actions.set_demand_outcome(self.conn, s, sku, "not added: over budget")
                return [nlg.say("skip_item", s.language)]
            return None

        if t in ("suggest_qty", "qty", "confirm_count", "stock_offer", "alt_offer", "cross_sell"):
            if p.has("remove_item") or self._other_product(s, p, sku):
                return None                                                 # treat as new content
            if p.has("ask_why") and not p.orders:
                return None                                                 # "8 kyon?" asks about the number; it does not accept it
            volume = next((m.pack for m in orders_said if m.pack and m.pack != self._p(sku).measure), None) or next((pk for pk in p.packs if pk != self._p(sku).measure and not p.with_role("price", "stock")), None)
            if volume and t in ("cross_sell", "suggest_qty", "qty", "alt_offer"):
                s.pending = None                                            # e.g. "10 litre bhej dena" for Saffola Gold
                p_fam = self._p(sku)
                return self._handle_mention(s, ItemMention(keywords=sorted(p_fam.brand_tokens | p_fam.variant_tokens), pack=volume))
            if unit == "box":
                s.pending = {"type": "qty", "sku": sku, "reason": "box", "retries": pend.get("retries", 0) + 1}
                return []
            if relative == "more_than_last" or (relative == "vague" and qty is None):
                last = self._history(s).get(sku)
                s.pending = {"type": "qty", "sku": sku, "reason": "more_than_last" if last else "missing", "last": last.last_qty if last else None}
                return []
            if relative == "same_as_last" and qty is None:
                last = self._history(s).get(sku)
                if last:
                    s.pending = None
                    return self._set_line(s, sku, last.last_qty)
            if qty is not None:
                if t == "stock_offer" and qty > pend["available"]:
                    pend["requested"] = qty
                    return []
                s.pending = None
                if t == "stock_offer":
                    actions.set_demand_outcome(self.conn, s, sku, f"partially supplied: {qty} of {pend['requested']} requested")
                return self._set_line(s, sku, qty)
            if t == "qty":
                if no or p.has("not_interested", "done"):
                    s.pending = None
                    return [nlg.say("skip_item", s.language)]
                return None
            if yes and t == "suggest_qty" and p.unknown_tokens:
                last = self._history(s).get(sku)                           # "<something unclear> kar dijiye": a quantity may have been mis-heard
                s.pending = {"type": "qty", "sku": sku, "reason": "missing", "last": last.last_qty if last else None}
                return [nlg.say("unclear", s.language)]
            if yes:
                s.pending = None
                if t == "alt_offer":
                    last = self._history(s).get(sku)
                    actions.set_demand_outcome(self.conn, s, pend.get("for", ""), f"not supplied; alternative {sku} accepted")
                    s.pending = {"type": "qty", "sku": sku, "reason": "missing", "last": last.last_qty if last else None}
                    self._set_focus(s, sku)
                    return []
                if t == "stock_offer":
                    actions.set_demand_outcome(self.conn, s, sku, f"partially supplied: {pend['available']} of {pend['requested']} requested")
                if t == "cross_sell":
                    trail.log(self.conn, s, "cross_sell_accepted", f"Retailer accepted the cross-sell {sku}", sku_id=sku)
                return self._set_line(s, sku, pend["available"] if t == "stock_offer" else pend["qty"])
            if no or p.has("done", "not_interested"):
                s.pending = None
                if t == "confirm_count":
                    s.pending = {"type": "qty", "sku": sku, "reason": "missing"}
                    return []
                if t == "stock_offer":
                    actions.set_demand_outcome(self.conn, s, sku, f"not supplied: retailer declined the {pend['available']} available")
                if t == "cross_sell":
                    trail.log(self.conn, s, "cross_sell_declined", f"Retailer declined the cross-sell {sku}; not offered again", sku_id=sku)
                parts = [nlg.say("skip_item" if t == "stock_offer" else "no_problem", s.language)]
                if (t == "cross_sell" or p.has("done")) and s.basket:
                    s.wrapping = True                                        # _continue goes straight to the (single) read-back
                return parts
            return None

        if t in ("pack", "volume_pack", "product", "line"):
            carry = pend.get("carry", {})
            first = orders_said[0] if orders_said else (p.items[0] if p.items else None)
            kws = set(first.keywords) if first is not None and first.keywords else set()
            pack = (first.pack if first is not None else None) or (p.packs[0] if p.packs else None)
            cands = [self._p(x) for x in pend["skus"]]
            if t == "line" and p.ordinal is not None:
                idx = p.ordinal - 1 if p.ordinal > 0 else len(cands) - 1
                if 0 <= idx < len(cands):
                    s.pending = None
                    return self._apply_quantity(s, cands[idx].sku_id, dict(carry))
            if kws and not any(kws <= c.all_tokens for c in cands):
                return None                                                 # a different product: new content
            if pack is None:
                for n in p.numbers:                                         # "500 wala" -> the 500 ml pack; "5 wala" -> 5 litre
                    hit = [c for c in cands if c.measure[0] in (n, n * 1000)]
                    if len(hit) == 1:
                        pack = hit[0].measure
                        qty = None if qty == n else qty
                        break
            size = first.size_word if first is not None else None
            size = size or ("small" if set(lexicon.canon_tokens(p.text)) & _SMALL else ("large" if set(lexicon.canon_tokens(p.text)) & _LARGE else None))
            if pack is None and size and len({c.measure for c in cands}) == 2:
                ordered = sorted(cands, key=lambda c: c.measure[0])
                pack = (ordered[0] if size == "small" else ordered[-1]).measure
            if pack is None and not kws:
                if no or p.has("done", "not_interested"):
                    s.pending = None
                    return [nlg.say("skip_item", s.language)]
                return None
            res = catalog.resolve(self.products, kws, pack, within=pend["skus"])
            exact = [c.sku_id for c in cands if (pack is None or c.measure == pack) and (not kws or kws <= c.all_tokens)]
            if res.status != "resolved" and len(exact) == 1:
                res = catalog.Resolution("resolved", exact, [self._p(exact[0]).family])
            if res.status == "resolved":
                chosen = res.skus[0]
                s.pending = None
                if t == "volume_pack":
                    count = pend["total"] // self._p(chosen).measure[0]
                    s.pending = {"type": "confirm_count", "sku": chosen, "qty": count}
                    self._set_focus(s, chosen)
                    return []
                if carry.get("remove"):
                    actions.basket_remove(self.conn, s, chosen)
                    return [nlg.say("removed", s.language, product=self._name(s, chosen))]
                merged = dict(carry)
                if qty is not None and merged.get("quantity") is None:
                    merged.update({"quantity": qty, "unit": unit})
                return self._apply_quantity(s, chosen, merged)
            if res.status in ("need_pack", "need_product") and res.skus and len(res.skus) < len(pend["skus"]):
                families = res.families
                s.pending = {"type": "pack" if len(families) == 1 else "product", "skus": res.skus, "family": families[0], "families": families, "carry": carry}
                return []
            return None

        if t == "anything_else":
            return None
        if t == "new_order_after_complaint":
            if yes or p.has("go_ahead"):
                s.pending, s.phase = None, "discovery"
                return [nlg.say("discovery", s.language)] if not (p.items or p.has("shelf_low")) else None
            if no or p.has("not_interested", "done", "goodbye"):
                self._close(s, "complaint_logged")
                return [nlg.say("complaint_close", s.language)]
            s.pending = None
            return None
        if t == "escalate_offer":
            if yes:
                actions.create_handoff(self.conn, s, "human_request", "Assistant could not understand the retailer after repeated attempts; retailer accepted a human callback.", "normal")
                self._close(s, "handoff")
                return [nlg.say("human", s.language)]
            s.pending = pend.get("resume")
            return [] if no else None
        return None

    def _need(self, s: Session, p: ParsedTurn) -> list[str]:
        """Retailer described their own shelf stock (or asked what to buy): recommend from their history."""
        mention = next((m for m in p.items if m.keywords), None)
        need = set(mention.keywords) if mention else set()
        out_words = {"khatam", "खत्म", "ख़त्म", "finish", "finished", "ran out", "khali", "खाली", "संपलं", "संपला", "संपले"}
        shelf_state = "out" if lexicon.contains(lexicon.canon_tokens(p.text), lexicon.phrase_set(sorted(out_words))) else "low"
        if need:
            for prod in self.products.values():
                if need <= prod.all_tokens:
                    s.shelf[prod.family] = shelf_state               # the retailer's statement, not a measured fact
        recs = actions.recommendations(self.conn, s, need or None)
        if mention is not None and mention.pack:                              # a specific pack was named: answer about that pack
            res = catalog.resolve(self.products, need, mention.pack)
            if res.status == "resolved":
                check = actions.validate_quantity(self.conn, s.retailer_id, res.skus[0], 1)
                if check.problem in ("out_of_stock", "stock_unverified"):
                    s.phase = "ordering"
                    return self._stock_problem(s, res.skus[0], None, check)
                recs = [r for r in recs if r.sku_id == res.skus[0]]
        if not recs:
            if mention is not None:
                s.todo = [{**mention.model_dump(), "role": "order"}] + s.todo   # not in history: treat it as a normal product request
                return []
            s.pending = {"type": "product_open"}
            return []
        top = recs[0]
        hist = self._history(s)[top.sku_id]
        s.pending = {"type": "suggest_qty", "sku": top.sku_id, "qty": top.quantity, "last": hist.last_qty, "days": hist.days_since,
                     "capped": top.facts.get("capped_by"), "score": top.score}
        s.last_reco = {"sku": top.sku_id, "qty": top.quantity, "kind": "replenish", "facts": top.facts, "need_stated": bool(need)}
        trail.log(self.conn, s, "recommendation_made",
                  f"Suggested {top.sku_id} x {top.quantity}: avg {top.facts.get('avg_monthly_qty')}/month x {top.facts.get('freq_days')}-day cycle = {top.facts.get('cycle_need')}; "
                  f"last order {top.facts.get('last_qty')}, {top.facts.get('days_since')} days ago; distributor stock {top.facts.get('stock')}"
                  + ("; retailer said it is running low" if need else ""), sku_id=top.sku_id, facts=top.facts)
        self._set_focus(s, top.sku_id)
        s.phase = "ordering"
        return []

    def _explain(self, s: Session) -> list[str]:
        """'Why?': the source facts and the rule behind the last suggestion. No reasoning beyond those facts."""
        reco = s.last_reco
        if not reco:
            return [nlg.say("why_none", s.language)]
        sku, facts, L = reco["sku"], reco["facts"], s.language
        if not facts.get("in_history", True) and "avg_monthly_qty" not in facts:
            return [nlg.say("why_hint", L, product=self._name(s, sku))]
        parts = [nlg.say("why_need", L)] if reco.get("need_stated") else []
        parts.append(nlg.say("why_qty", L, product=self._name(s, sku), avg=facts.get("avg_monthly_qty"), freq=facts.get("freq_days"), cycle=self._qty(s, sku, facts.get("cycle_need", reco["qty"])),
                             last=self._qty(s, sku, facts.get("last_qty", 0)), days=facts.get("days_since"), stock=facts.get("stock")))
        if facts.get("capped_by") == "stock":
            parts.append(nlg.say("why_capped", L))
        trail.log(self.conn, s, "recommendation_explained", f"Explained the suggestion for {sku} from purchase history, cadence and stock", sku_id=sku)
        return parts

    def _handle_mention(self, s: Session, m: ItemMention) -> list[str]:
        keywords = set(m.keywords) or set(s.focus)
        pack, numbers, quantity = m.pack, list(m.numbers), m.quantity
        if not m.keywords and pack is None and s.focus_sku:                  # "10 box chahiye" about the product under discussion
            return self._apply_quantity(s, s.focus_sku, {"quantity": quantity if quantity is not None else (numbers[0] if numbers else None),
                                                         "unit": m.unit, "relative": m.relative, "increment": m.increment, "issue": m.quantity_issue})
        if not keywords:
            s.pending = {"type": "product_open"}
            return []
        res = catalog.resolve(self.products, keywords, pack)
        if res.status == "unknown":
            return [nlg.say("unknown_product", s.language)]
        if pack is None and numbers:                                        # is a bare number a pack size ("Parachute 500 10")?
            measures = {self._p(x).measure[0] for x in res.skus}
            for n in list(numbers):
                if n in measures and (len(numbers) > 1 or quantity is not None or res.status == "need_pack"):
                    unit = next(self._p(x).measure[1] for x in res.skus if self._p(x).measure[0] == n)
                    pack = (n, unit)
                    numbers.remove(n)
                    res = catalog.resolve(self.products, keywords, pack)
                    break
        if quantity is None and numbers:
            quantity = numbers[0]
        carry = {"quantity": quantity, "unit": m.unit, "relative": m.relative, "increment": m.increment, "issue": m.quantity_issue}
        if res.status == "resolved":
            return self._apply_quantity(s, res.skus[0], carry)
        if res.status == "volume":
            if len(res.skus) == 1:
                sku = res.skus[0]
                s.pending = {"type": "confirm_count", "sku": sku, "qty": pack[0] // self._p(sku).measure[0]}
                self._set_focus(s, sku)
            else:
                s.pending = {"type": "volume_pack", "skus": res.skus, "total": pack[0], "carry": carry}
                s.focus = sorted(keywords)
            return []
        in_basket = [x for x in res.skus if x in s.basket]
        if res.status == "need_pack" and len(in_basket) == 1 and quantity is not None:
            # "make the Parachute 15": only one Parachute pack is in the order, so the reference is clear.
            trail.log(self.conn, s, "reference_resolved", f"'{' '.join(sorted(keywords))}' taken to mean the line already in the draft ({in_basket[0]})", sku_id=in_basket[0])
            return self._apply_quantity(s, in_basket[0], carry)
        hist = self._history(s)
        skus = sorted(res.skus, key=lambda x: (x not in hist, x))             # options the retailer has bought come first
        families = list(dict.fromkeys(self._p(x).family for x in skus))
        if res.status == "need_product":
            s.pending = {"type": "product", "skus": skus, "families": families, "family": families[0], "carry": carry}
        else:
            s.pending = {"type": "pack", "skus": sorted(res.skus, key=lambda x: self._p(x).measure[0]), "family": families[0], "families": families, "carry": carry}
        s.focus = sorted(keywords)
        return []

    def _apply_quantity(self, s: Session, sku: str, carry: dict) -> list[str]:
        self._set_focus(s, sku)
        last = self._history(s).get(sku)
        last_qty = last.last_qty if last else None
        if carry.get("remove"):
            return [nlg.say("removed", s.language, product=self._name(s, sku))] if actions.basket_remove(self.conn, s, sku) else []
        if carry.get("unit") == "box":
            s.pending = {"type": "qty", "sku": sku, "reason": "box"}      # no conversion is supplied: never guess
            return []
        if carry.get("issue"):
            why = {"fractional": "is not a whole number of sellable units", "conflict": "names two different quantities"}.get(carry["issue"], "could not be understood with certainty")
            trail.log(self.conn, s, "quantity_unclear", f"The quantity said for {sku} {why}; nothing was added and the retailer is asked", sku_id=sku, issue=carry["issue"])
            s.pending = {"type": "qty", "sku": sku, "reason": "unclear", "last": last_qty}
            return [nlg.say("qty_unclear", s.language)]
        relative, qty = carry.get("relative"), carry.get("quantity")
        if relative == "more_than_last":
            s.pending = {"type": "qty", "sku": sku, "reason": "more_than_last" if last_qty else "missing", "last": last_qty}
            return []
        if relative == "same_as_last" and qty is None and last_qty:
            qty = last_qty
        if qty is None:
            s.pending = {"type": "qty", "sku": sku, "reason": "missing", "last": last_qty}
            return []
        if carry.get("increment") and sku in s.basket:
            qty += s.basket[sku]
        return self._set_line(s, sku, qty)

    def _set_line(self, s: Session, sku: str, qty: int) -> list[str]:
        existed = sku in s.basket
        self._set_focus(s, sku)
        if self._budget_enforced(s):                                        # checked in the backend before anything changes
            stock_ok = actions.validate_quantity(self.conn, s.retailer_id, sku, qty)
            budget = actions.check_budget(self.conn, s, sku, qty)
            if stock_ok.ok and not budget.within:
                s.pending = {"type": "budget_offer", "sku": sku, "requested": qty, "fit": budget.fit_quantity, "total": budget.total_after_paise, "over": budget.over_by_paise}
                trail.log(self.conn, s, "budget_exceeded", f"{sku} x {qty} would make the total {self._money(budget.total_after_paise)}, over the {self._money(s.budget_paise)} budget; "
                          f"not added; {budget.fit_quantity} would fit", sku_id=sku, requested=qty, fit=budget.fit_quantity, over_by_paise=budget.over_by_paise)
                return []
        check = actions.basket_set(self.conn, s, sku, qty)
        if check.ok:
            if s.phase != "confirm":
                s.phase = "ordering"
            parts = [nlg.say("updated" if existed else "added", s.language, product=self._name(s, sku), qty=self._qty(s, sku, qty))]
            state = actions.budget_state(self.conn, s)
            if state is not None:
                if state["remaining_paise"] < 0:
                    parts.append(nlg.say("budget_soft_note", s.language, total=self._money(state["total_paise"]), budget=self._money(state["amount_paise"]), over=self._money(-state["remaining_paise"])))
                else:
                    parts.append(nlg.say("budget_remaining", s.language, remaining=self._money(state["remaining_paise"])))
            return parts
        return self._stock_problem(s, sku, qty, check)

    def _stock_problem(self, s: Session, sku: str, qty: int | None, check: actions.QuantityCheck, changed: bool = False) -> list[str]:
        L = s.language
        prefix = [nlg.say("stock_changed", L)] if changed else []
        asked = f"{qty}" if qty is not None else "an unstated quantity"
        if check.problem == "out_of_stock":
            actions.record_demand_signal(self.conn, s, "unmet_demand_out_of_stock", f"Asked for {asked} of {sku}; distributor {s.distributor_id} has 0.", sku,
                                         requested_qty=qty, available_units=0, outcome="not supplied: out of stock")
            parts = prefix + [nlg.say("oos", L, product=self._name(s, sku))]
            alt = self._alternative(s, sku)
            if alt:
                s.pending = {"type": "alt_offer", "sku": alt, "for": sku}
            return parts
        if check.problem == "exceeds_stock":
            actions.record_demand_signal(self.conn, s, "unmet_demand_shortfall", f"Asked for {asked} of {sku}; only {check.available_units} available at {s.distributor_id}.", sku,
                                         requested_qty=qty, available_units=check.available_units, outcome="pending: available quantity offered")
            s.pending = {"type": "stock_offer", "sku": sku, "available": check.available_units, "requested": qty}
            return prefix
        if check.problem == "stock_unverified":
            actions.create_handoff(self.conn, s, "stock_unverified", f"No stock record for {sku} at {s.distributor_id}; retailer asked for {asked}.", "normal")
            return prefix + [nlg.say("stock_unverified", L, product=self._name(s, sku))]
        if check.problem == "below_moq":
            s.pending = {"type": "qty", "sku": sku, "reason": "moq"}
            return prefix
        s.pending = {"type": "qty", "sku": sku, "reason": "missing"}
        return prefix

    def _alternative(self, s: Session, sku: str) -> str | None:
        """One relevant in-stock alternative: another pack of the same product, else a same-category item they already buy."""
        p = self._p(sku)
        hist = self._history(s)

        def in_stock(x: str) -> bool:
            st = actions.check_stock(self.conn, s.retailer_id, x)
            return st.available_units is not None and st.available_units >= self._p(x).moq_units

        same_family = [x for x, q in self.products.items() if q.family == p.family and x != sku and x not in s.basket and in_stock(x)]
        if same_family:
            return sorted(same_family, key=lambda x: (x not in hist, abs(self._p(x).measure[0] - p.measure[0])))[0]
        same_category = [x for x in hist if self.products[x].category == p.category and x != sku and x not in s.basket and in_stock(x)]
        return sorted(same_category, key=lambda x: -hist[x].due_ratio)[0] if same_category else None

    def _target_in_basket(self, s: Session, p: ParsedTurn) -> tuple[str | None, list[str]]:
        """Which basket line does a change refer to? Returns (sku or None when unclear, candidates)."""
        mention = next((m for m in p.orders if m.keywords or m.pack), None)
        if mention is not None:
            kws = set(mention.keywords) or set(s.focus)
            matches = [x for x in s.basket if kws <= self._p(x).all_tokens and (mention.pack is None or self._p(x).measure == mention.pack)]
            return (matches[0], matches) if len(matches) == 1 else (None, matches)
        lines = list(s.basket)
        if p.ordinal is not None:                                            # "the first one", "last wala"
            idx = p.ordinal - 1 if p.ordinal > 0 else len(lines) - 1
            return (lines[idx], [lines[idx]]) if 0 <= idx < len(lines) else (None, lines)
        if p.old_quantity is not None:                                       # "10 nahi 15": the line that currently has 10
            hits = [x for x in lines if s.basket[x] == p.old_quantity]
            if len(hits) == 1:
                return hits[0], hits
        if len(lines) == 1:
            return lines[0], lines
        if s.phase != "confirm" and s.focus_sku in s.basket:                  # "it" = the product just discussed
            return s.focus_sku, [s.focus_sku]
        return None, lines                                                   # after a multi-line read-back "make it 12" is not clear

    def _change(self, s: Session, p: ParsedTurn) -> list[str]:
        qty = p.new_quantity if p.new_quantity is not None else (p.numbers[-1] if p.numbers else None)
        sku, matches = self._target_in_basket(s, p)
        if qty is None:
            return []
        pending_sku = (s.pending or {}).get("sku")
        if sku is None and pending_sku and p.ordinal is None:
            sku = pending_sku                                                # "15 kar do" while a quantity is being discussed
        if sku is None:
            if not matches:
                return [nlg.say("empty_basket", s.language)]
            s.pending = {"type": "line", "skus": matches, "carry": {"quantity": qty}}   # ask which line; change nothing yet
            trail.log(self.conn, s, "reference_unclear", "A quantity change did not say which item; asked instead of guessing", new_quantity=qty)
            return []
        s.pending = None
        if any(i.unit == "box" for i in p.orders):                           # "10 piece nahi, 10 box": still no conversion to guess
            s.pending = {"type": "qty", "sku": sku, "reason": "box"}
            self._set_focus(s, sku)
            return []
        return self._set_line(s, sku, qty)

    def _remove(self, s: Session, p: ParsedTurn) -> list[str]:
        parts: list[str] = []
        for m in p.with_role("remove"):
            kws = set(m.keywords) or set(s.focus)
            matches = [x for x in s.basket if kws and kws <= self._p(x).all_tokens and (m.pack is None or self._p(x).measure == m.pack)]
            if len(matches) == 1:
                actions.basket_remove(self.conn, s, matches[0])
                parts.append(nlg.say("removed", s.language, product=self._name(s, matches[0])))
            elif len(matches) > 1:
                s.pending = {"type": "line", "skus": matches, "carry": {"remove": True}}
                return parts
            elif s.pending and s.pending.get("sku") and kws <= self._p(s.pending["sku"]).all_tokens:
                s.pending = None                                             # declining the product currently on offer
                parts.append(nlg.say("no_problem", s.language))
        if (s.pending or {}).get("type") in ("anything_else", "order_confirm"):
            s.pending = None
        return parts

    def _answer_question(self, s: Session, p: ParsedTurn) -> list[str]:
        """Price, stock and pack questions, answered only from catalogue and stock actions."""
        L = s.language
        if not p.has("ask_price", "ask_stock", "ask_catalogue"):
            return []
        mention = next((m for m in p.with_role("price", "stock") if m.keywords or m.pack), None) or next((m for m in p.items if m.keywords or m.pack), None)
        kws = (set(mention.keywords) if mention else set()) or set(s.focus)
        if not kws:
            return [nlg.say("ask_which_product", L)]
        res = catalog.resolve(self.products, kws, mention.pack if mention else None)
        if res.status == "unknown":
            return [nlg.say("unknown_product", L)]
        skus = res.skus[:3]
        s.focus = sorted(kws)                                                 # a follow-up like "to 200 ml ke 10 de do" is about this product
        if res.status == "resolved":
            s.focus_sku = res.skus[0]
        if mention is None and s.focus_sku in res.skus:
            skus = [s.focus_sku]                                              # "what is the rate?" about the item just discussed
        parts = []
        if p.has("ask_catalogue") or (res.status == "need_product" and not p.has("ask_price", "ask_stock")):
            fam = self._p(skus[0]).family
            packs = [nlg.pack_text(self._p(x), L) for x in res.skus if self._p(x).family == fam]
            return [nlg.say("catalogue", L, family=nlg.family_text(fam, L), options=", ".join(packs))]
        for x in skus:
            prod = self._p(x)
            if p.has("ask_price"):
                parts.append(nlg.say("price", L, product=self._name(s, x), price=nlg.money(prod.billing_price_paise), unit=nlg.unit_word(prod, 1, L), mrp=nlg.money(prod.mrp_paise)))
            if p.has("ask_stock"):
                st = actions.check_stock(self.conn, s.retailer_id, x)
                if st.status == "unverified":
                    parts.append(nlg.say("stock_unverified", L, product=self._name(s, x)))
                elif st.available_units == 0:
                    parts.append(nlg.say("stock_no", L, product=self._name(s, x)))
                    actions.record_demand_signal(self.conn, s, "unmet_demand_out_of_stock", f"Asked whether {x} is available; distributor {s.distributor_id} has 0.", x,
                                                 available_units=0, outcome="not supplied: out of stock")
                else:
                    parts.append(nlg.say("stock_yes", L, product=self._name(s, x), n=self._qty(s, x, st.available_units)))
        return parts

    # ---------------------------------------------------------------------------------------------------------- commit
    def _commit(self, s: Session, tid: int, decision=None) -> list[str]:
        rb = s.readback
        if not (rb and rb["version"] == s.basket_version and rb.get("delivered")):
            # A yes cannot confirm an order that was not heard in full: read it again, completely.
            trail.log(self.conn, s, "confirmation_rejected", "A yes arrived before the current read-back had been delivered in full; order read again",
                      delivery=(rb or {}).get("delivery"), transcript_id=tid)
            actions.invalidate_readback(self.conn, s, "yes received before the read-back was delivered in full")
            return [nlg.say("readback_again", s.language), self._readback(s)]
        if not actions.record_confirmation(self.conn, s, tid):
            return [nlg.say("confirm_reask", s.language)]
        result = orders.finalize_order(self.conn, s)
        actions._log(self.conn, s.session_id, "finalize_order", {"basket_version": s.basket_version}, {"status": result.status, "detail": result.detail, "problems": result.problems})
        if result.status in ("committed", "duplicate"):
            s.order_id = result.order["order_id"]
            parts: list[str] = []
            if decision is not None and decision.delivery_request:
                actions.create_handoff(self.conn, s, "delivery_request", f"Order {s.order_id} was confirmed and saved. The retailer also asked about delivery timing: "
                                       f"{decision.delivery_request!r}. No delivery date was promised.", "normal")
                parts.append(nlg.say("delivery_no_promise", s.language))
            self._close(s, "order_placed")
            return parts + [nlg.say("order_done", s.language, total=nlg.money(result.order["total_value_paise"]))]
        if result.status == "stock_changed":
            trail.log(self.conn, s, "order_blocked", "Stock fell below the confirmed quantity before commit; nothing saved, nothing decremented", problems=result.problems)
            actions.invalidate_readback(self.conn, s, "stock changed before commit")
            problem = result.problems[0]
            sku, wanted = problem["sku_id"], problem["requested"]
            actions.basket_remove(self.conn, s, sku)                         # nothing is silently reduced: the line is re-agreed
            s.phase = "confirm"                                              # after re-agreement a fresh full read-back follows
            check = actions.validate_quantity(self.conn, s.retailer_id, sku, wanted)
            parts = self._stock_problem(s, sku, wanted, check, changed=True)
            return parts + self._continue(s)
        if result.status == "price_changed":
            trail.log(self.conn, s, "order_blocked", "A price changed after the read-back; nothing saved; order read again")
            actions.invalidate_readback(self.conn, s, "price changed before commit")
            return [nlg.say("price_changed", s.language), self._readback(s)]
        if result.status == "persistence_error":
            draft = ", ".join(f"{sku} x {q}" for sku, q in s.basket.items())
            trail.log(self.conn, s, "order_blocked", f"Order could not be saved ({result.detail}); rolled back; success was not announced")
            actions.create_handoff(self.conn, s, "system_error", f"Order could not be persisted ({result.detail}). Confirmed draft to re-enter manually: {draft}.", "high")
            self._close(s, "failed_persistence")
            return [nlg.say("order_failed", s.language)]                    # success is never announced
        return [nlg.say("confirm_reask", s.language)]


from .nlu.rules import LARGE as _LARGE, SMALL as _SMALL  # noqa: E402  (size words for pack answers)

_CALL_WORDS = lexicon.phrase_set(["call", "कॉल", "phone", "फोन", "ring", "callback", "call back"])
_NUMBER_CRITICAL = ("order_confirm", "budget_offer", "stock_offer", "confirm_count", "callback_consent", "suggest_qty", "cross_sell")
_BARE_YES = {lexicon.canon(w) for w in ("haan", "ha", "han", "ji", "yes", "yeah", "haanji", "हाँ", "जी", "हो", "होय")}
_BUDGET_FIRM = lexicon.phrase_set(["pakki", "pakka", "पक्की", "पक्का", "firm", "strict", "strictly", "limit", "seema", "सीमा", "fixed", "bilkul", "isse zyada nahi", "zyada nahi",
                                   "ज्यादा नहीं", "not more", "no more", "upar nahi", "ऊपर नहीं", "hard limit", "maximum", "max"])
_BUDGET_FLEX = lexicon.phrase_set(["thoda upar", "थोड़ा ऊपर", "upar chalega", "ऊपर चलेगा", "chal jayega", "चल जाएगा", "chalega", "चलेगा", "flexible", "little over", "bit over",
                                   "slightly over", "thoda zyada chalega", "approx", "around", "lagbhag", "लगभग", "preference", "not firm", "not strict", "over is fine", "over is ok"])
