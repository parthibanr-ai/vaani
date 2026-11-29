"""Tool declarations for Gemini Live and their server-side execution."""
import asyncio
import time

from google.genai import types

from app import audit, auth
from app.connectors import inventory, records, ticketing
from app.tools.confirm import ConfirmationGate

LEVELS = ["low", "medium", "high"]


def _decl(name, description, properties, required):
    return types.FunctionDeclaration(
        name=name,
        description=description,
        behavior=types.Behavior.BLOCKING,
        parameters_json_schema={"type": "object", "properties": properties, "required": required},
    )


S = {"type": "string"}
ASSET = {"type": "string", "description": "Asset ID such as P-3 (Pump 3) or C-1 (Compressor 1)"}

DECLARATIONS = [
    _decl("search_knowledge",
          "Search company documents, tickets, wikis, chats and field tips. Call before "
          "answering any question about equipment, procedures or past faults.",
          {"query_english": {**S, "description": "Short English search query"},
           "original_question": {**S, "description": "The user's own words"}},
          ["query_english"]),
    _decl("check_stock", "Check spare part stock.",
          {"part": {**S, "description": "Part number, or English part name such as 'seal'"}},
          ["part"]),
    _decl("raise_ticket", "Propose a maintenance ticket. Needs spoken confirmation.",
          {"asset_id": ASSET, "title": {**S, "description": "Short fault title in English"},
           "description": S,
           "priority": {"type": "string", "enum": LEVELS},
           "part_id": {**S, "description": "Spare part the job needs, if the procedures name one, "
                                           "for example MS-45 for a pump seal"}},
          ["asset_id", "title", "priority"]),
    _decl("log_fault", "Propose a fault log entry. Needs spoken confirmation.",
          {"asset_id": ASSET, "symptom": S, "severity": {"type": "string", "enum": LEVELS}},
          ["asset_id", "symptom", "severity"]),
    _decl("update_record", "Propose a change to an asset record. Needs spoken confirmation.",
          {"asset_id": ASSET,
           "field": {"type": "string", "enum": list(records.EDITABLE_FIELDS)}, "value": S},
          ["asset_id", "field", "value"]),
    _decl("request_part",
          "Propose asking for spare parts, only when the user asks for them. It goes to the "
          "supervisor for approval. Get part_id from check_stock; never ask the user for it. "
          "Needs spoken confirmation.",
          {"part_id": S, "quantity": {"type": "integer"}}, ["part_id", "quantity"]),
    _decl("resolve_ticket",
          "Propose closing a ticket with what fixed it. Needs spoken confirmation. Use "
          "list_tickets first if you do not know the ticket ID.",
          {"ticket_id": S, "fix": {**S, "description": "What fixed it, in English, as the user said"}},
          ["ticket_id", "fix"]),
    _decl("set_ticket_status", "Propose changing a ticket's status. Needs spoken confirmation.",
          {"ticket_id": S,
           "status": {"type": "string", "enum": ["open", "in_progress", "waiting_part"]}},
          ["ticket_id", "status"]),
    _decl("record_safety_steps",
          "Propose recording the isolation or safety steps the user SAYS they have completed. "
          "Needs spoken confirmation.",
          {"asset_id": ASSET,
           "steps": {**S, "description": "Only the completed steps, in English"}},
          ["asset_id", "steps"]),
    _decl("list_tickets", "Look up tickets and their status.",
          {"scope": {"type": "string", "enum": ["mine", "all_open"]}, "asset_id": ASSET},
          ["scope"]),
    _decl("shift_summary",
          "Handover summary: open tickets, what was resolved or logged in the last 12 hours, and "
          "purchase requests waiting.", {}, []),
    _decl("save_field_note",
          "Propose saving a field tip so others can find it. Write issue and fix in English. "
          "Needs spoken confirmation.",
          {"asset_id": ASSET, "issue": S, "fix": S}, ["asset_id", "issue", "fix"]),
    _decl("confirm_action",
          "Execute the pending action. Call only after you read it back and the user answered yes.",
          {"action_id": S}, ["action_id"]),
    _decl("cancel_action", "Discard the pending action when the user declines or changes it.",
          {"action_id": S}, ["action_id"]),
]

EXECUTORS = {
    "raise_ticket": lambda store, user, a: ticketing.raise_ticket(
        store, user.id, a["asset_id"], a["title"], a.get("description", ""), a["priority"]),
    "log_fault": lambda store, user, a: records.log_fault(
        store, user.id, a["asset_id"], a["symptom"], a["severity"]),
    "update_record": lambda store, user, a: records.update_record(
        store, user.id, a["asset_id"], a["field"], a["value"]),
    "request_part": lambda store, user, a: {
        **inventory.create_purchase_request(
            store, user.id, a["part_id"], a["quantity"], auth.approver_for(user).id),
        "sent_to": auth.approver_for(user).name},
    "resolve_ticket": lambda store, user, a: ticketing.resolve(
        store, user.id, a["ticket_id"], a["fix"]),
    "set_ticket_status": lambda store, user, a: ticketing.set_status(
        store, user.id, a["ticket_id"], a["status"]),
    "record_safety_steps": lambda store, user, a: ticketing.record_safety_steps(
        store, user.id, a["asset_id"], a["steps"]),
    "save_field_note": lambda store, user, a: records.save_field_note(
        store, user.id, a["asset_id"], a["issue"], a["fix"]),
}

SCHEMAS = {d.name: d.parameters_json_schema for d in DECLARATIONS}


def validate(store, name, args):
    """Return an error message, or None. Model-supplied arguments are not trusted."""
    schema = SCHEMAS[name]
    for key in schema["required"]:
        if args.get(key) in (None, ""):
            return f"missing {key}"
    for key, value in args.items():
        spec = schema["properties"].get(key)
        if spec is None:
            return f"unknown argument {key}"
        expected = int if spec["type"] == "integer" else str
        if not isinstance(value, expected):
            return f"{key} has the wrong type"
        if "enum" in spec and value not in spec["enum"]:
            return f"{key} must be one of {spec['enum']}"
    if "asset_id" in args and store.get("assets", args["asset_id"]) is None:
        return f"unknown asset {args['asset_id']}; known: {sorted(store.all('assets'))}"
    if args.get("part_id") and store.get("stock", args["part_id"]) is None:
        return f"unknown part {args['part_id']}; known: {sorted(store.all('stock'))}"
    if "ticket_id" in args:
        ticket = store.get("tickets", args["ticket_id"])
        if ticket is None:
            return f"unknown ticket {args['ticket_id']}; use list_tickets to find the ID"
        if name == "resolve_ticket" and ticket["status"] == "resolved":
            return f"ticket {args['ticket_id']} is already resolved"
    if "quantity" in args and not 1 <= args["quantity"] <= 1000:
        return "quantity must be between 1 and 1000"
    return None


def summarise(store, name, args):
    asset = (store.get("assets", args.get("asset_id", "")) or {})
    where = f"{asset.get('name')} at {asset.get('plant')}" if asset else ""
    if name == "raise_ticket":
        return f"{args['priority'].title()}-priority ticket for {where}: {args['title']}"
    if name == "log_fault":
        return f"{args['severity'].title()}-severity fault on {where}: {args['symptom']}"
    if name == "update_record":
        return f"Set {args['field']} of {where} to '{args['value']}'"
    if name == "request_part":
        return f"Ask the supervisor to approve {args['quantity']} x {args['part_id']}"
    if name in ("resolve_ticket", "set_ticket_status"):
        title = store.get("tickets", args["ticket_id"])["title"]
        if name == "resolve_ticket":
            return f"Close {args['ticket_id']} ({title}). Fix: {args['fix']}"
        return f"Set {args['ticket_id']} ({title}) to {args['status'].replace('_', ' ')}"
    if name == "record_safety_steps":
        return f"Record as done on {where}: {args['steps']}"
    return f"Field tip for {where}: {args['issue']}. Fix: {args['fix']}"


class ToolRouter:
    """One per voice session."""

    def __init__(self, store, knowledge, user, emit):
        self.store, self.knowledge, self.user, self.emit = store, knowledge, user, emit
        self.gate = ConfirmationGate()
        self.low_stock: set[str] = set()  # part_ids seen low in this session
        self.done: dict[str, dict] = {}  # action_id -> reply, for repeated confirms

    def _audit(self, event, **detail):
        audit.record(self.store, self.user.id, event, detail)

    async def dispatch(self, name, args) -> dict:
        args = dict(args or {})
        if name not in SCHEMAS:
            return {"error": f"unknown tool {name}"}
        if name == "confirm_action":
            return await self._confirm(args.get("action_id", ""))
        if name == "cancel_action":
            return await self.cancel(args.get("action_id", ""))
        if not self.user.can(name):
            self._audit("denied", tool=name, args=args)
            return {"error": "permission_denied",
                    "message": f"Role '{self.user.role}' may not use {name}."}
        error = validate(self.store, name, args)
        if error:
            return {"error": "invalid_arguments", "message": error}

        if name == "search_knowledge":
            found = await asyncio.to_thread(self.knowledge.search, args["query_english"])
            passages = [p.to_dict() for p in found]
            self._audit("query", query=args["query_english"],
                        said=args.get("original_question", ""),
                        sources=[p["source_id"] for p in passages])
            await self.emit({"type": "sources", "items": passages})
            if not passages:
                return {"found": False,
                        "message": "Nothing found. Say you do not know. Do not guess."}
            result = {"found": True, "passages": passages}
            past = [p["source_id"] for p in passages if p["type"] in ("ticket", "chat")]
            if past:
                result["must_say"] = (
                    f"In your first reply, mention the past case {', '.join(past)} in a few words "
                    "(ID, equipment, month) if it concerns a similar fault.")
            return result

        if name == "check_stock":
            matches = inventory.check_stock(self.store, args["part"])
            self._audit("query", stock=args["part"], parts=[m["part_id"] for m in matches])
            self.low_stock.update(m["part_id"] for m in matches if m["low_stock"])
            result = {"found": bool(matches), "parts": matches}
            if matches:
                result["must_say"] = " ".join(
                    f"{m['quantity']} x {m['part_id']} in stock at {m['plant']}."
                    + (" Say in one or two words that this is LOW. Do not offer to buy it."
                       if m["low_stock"] else "")
                    + self._on_order(m["part_id"])
                    for m in matches)
            else:
                result["must_say"] = ("There is no stock record for this part. Say that. Do not "
                                      "say it is out of stock or unavailable.")
            return result

        if name == "list_tickets":
            return self._list_tickets(args)
        if name == "shift_summary":
            return self._shift_summary()

        summary = summarise(self.store, name, args)
        known, warning = self._already_there(name, args)
        if warning:
            summary = f"{warning} {summary}"
        pending = self.gate.propose(name, args, summary, frozenset(known))
        self._audit("proposed", tool=name, args=args, action_id=pending.id, similar=sorted(known))
        await self.emit({"type": "pending", "action_id": pending.id, "summary": pending.summary})
        reply = {"status": "needs_confirmation", "action_id": pending.id,
                 "summary": pending.summary,
                 "message": "Nothing is written yet. Say this summary once, translated into the "
                            "session language, and ask for a yes."}
        if known:
            reply["must_say"] = (f"First say that {', '.join(sorted(known))} already exists for "
                                 "this, then ask whether to create another one anyway.")
        return reply

    def _already_there(self, name, args):
        """Return (ids, warning) for records that this write would probably duplicate."""
        if name == "raise_ticket":
            found = ticketing.similar_open(self.store, args["asset_id"], args["title"])
            if found:
                listed = ", ".join(f"{ticket_id} ({title})" for ticket_id, title in found[:3])
                return ([ticket_id for ticket_id, _ in found],
                        f"{listed} is already open on this equipment. Create ANOTHER?")
        if name == "request_part":
            request = inventory.outstanding_request(self.store, args["part_id"])
            if request:
                state = request["status"].replace("_", " ")
                return ([request["request_id"]],
                        f"ALREADY REQUESTED: {request['request_id']} for {args['part_id']} is "
                        f"{state}. Ask for MORE anyway?")
        return [], ""

    def _on_order(self, part_id):
        request = inventory.outstanding_request(self.store, part_id)
        if not request:
            return ""
        state = request["status"].replace("_", " ")
        return f" Purchase request {request['request_id']} for it is already {state}."

    @staticmethod
    def _brief(ticket):
        keys = ("ticket_id", "asset_name", "title", "priority", "status", "resolution",
                "purchase_request_id", "purchase_status", "created_by")
        return {k: ticket[k] for k in keys if ticket.get(k)}

    def _list_tickets(self, args):
        mine = args["scope"] == "mine"
        found = ticketing.listing(self.store, created_by=self.user.id if mine else None,
                                  asset_id=args.get("asset_id"))
        if not mine:
            found = [t for t in found if t["status"] != "resolved"]
        found.sort(key=lambda t: t["status"] == "resolved")  # active first, newest first
        self._audit("query", tickets=args["scope"], count=len(found))
        return {"found": bool(found), "total": len(found),
                "tickets": [self._brief(t) for t in found[:5]],
                "must_say": "Say each ticket ID and status briefly." if found
                            else "Say there are no such tickets."}

    def _shift_summary(self):
        since = time.time() - ticketing.SHIFT_SECONDS
        tickets = ticketing.listing(self.store)
        faults = [{"fault_id": i, "asset_id": f["asset_id"], "symptom": f["symptom"]}
                  for i, f in self.store.all("faults").items() if f["logged_at"] >= since]
        waiting = [{k: r[k] for k in ("request_id", "part_id", "quantity", "status")}
                   for r in inventory.requests(self.store) if r["status"] in inventory.OUTSTANDING]
        self._audit("query", shift_summary=True)
        return {
            "open_tickets": [self._brief(t) for t in tickets if t["status"] != "resolved"][:8],
            "resolved_last_12h": [self._brief(t) for t in tickets
                                  if t.get("resolved_at", 0) >= since][:8],
            "faults_logged_last_12h": faults[:8],
            "purchases_outstanding": waiting[:8],
            "must_say": "Give a short handover: counts first, then each open ticket in a few "
                        "words, then resolved work and purchases waiting. Add nothing else.",
        }

    def _repeat(self, action_id):
        return {**self.done[action_id],
                "message": "This was already saved once. Nothing new was written."}

    async def _confirm(self, action_id):
        if action_id in self.done:
            return self._repeat(action_id)
        pending, verdict = await self.gate.take_by_voice(action_id)
        if action_id in self.done:  # tapped while we were waiting for the spoken answer
            return self._repeat(action_id)
        if pending:
            return await self._execute(pending, "voice")
        self._audit("not_confirmed", action_id=action_id, reason=verdict,
                    heard=self.gate.last_heard)
        if verdict == "no":
            await self.emit({"type": "action_result", "action_id": action_id, "status": "cancelled"})
        return {"status": "not_executed", "reason": verdict,
                "message": "Nothing was written. Do not propose it again. In the session language, "
                           "ask one short yes-or-no question, then use the same action_id."}

    async def confirm_by_tap(self, action_id):
        pending = self.gate.take_by_tap(action_id)
        return await self._execute(pending, "tap") if pending else None

    async def cancel(self, action_id):
        if not self.gate.cancel(action_id):
            return {"status": "not_found"}
        self._audit("cancelled", action_id=action_id)
        await self.emit({"type": "action_result", "action_id": action_id, "status": "cancelled"})
        return {"status": "cancelled"}

    async def _execute(self, pending, how):
        """Write everything first, with no await, then report. A cancelled tool call or a
        dropped connection can then lose the report but never half of the write."""
        if not self.user.can(pending.tool):
            return {"error": "permission_denied"}
        error = validate(self.store, pending.tool, pending.args)  # may have changed since read-back
        if not error:
            new = set(self._already_there(pending.tool, pending.args)[0]) - pending.known
            if new:
                error = (f"{', '.join(sorted(new))} was created for this after the read-back. "
                         "Tell the user; propose again only if they still want another.")
        if error:
            await self.emit({"type": "action_result", "action_id": pending.id,
                             "status": "cancelled"})
            return {"status": "not_executed", "reason": error}
        result = EXECUTORS[pending.tool](self.store, self.user, pending.args)
        self._audit("executed", tool=pending.tool, args=pending.args, result=result, via=how)
        reply = {"status": "done", **result}
        self.done[pending.id] = reply
        events = [{"type": "action_result", "action_id": pending.id,
                   "status": "done", "result": result}]
        if pending.tool == "raise_ticket":
            extra, event = self._reorder(result["ticket_id"], pending.args)
            reply.update(extra)
            if event:
                events.append(event)
        if pending.tool == "request_part":
            reply["must_say"] = (f"Say request {result['request_id']} was sent to "
                                 f"{result['sent_to']} for approval. It is not ordered yet.")
        for event in events:
            await self.emit(event)
        return reply

    def _reorder(self, ticket_id, args):
        """After a ticket is saved, send any low spare it needs for approval.
        Return (extra reply fields, screen event or None)."""
        asset_id = args["asset_id"]
        part_id = args.get("part_id")
        if not (part_id and inventory.fits(self.store, part_id, asset_id)):
            part_id = next((p for p in sorted(self.low_stock)
                            if inventory.fits(self.store, p, asset_id)), None)
        if not part_id:
            return {}, None
        approver = auth.approver_for(self.user)
        request = inventory.reorder_for_ticket(
            self.store, self.user.id, ticket_id, part_id, approver.id)
        if not request:
            return {}, None
        request_id = request["request_id"]
        if request["created"]:
            self._audit("auto_purchase_request", request_id=request_id, part_id=part_id,
                        quantity=request["quantity"], ticket_id=ticket_id, approver=approver.id)
        event = {"type": "purchase", "request_id": request_id, "part_id": part_id,
                 "approver": approver.name, "created": request["created"]}
        stock = "is out of stock, so the ticket is waiting for the part" \
            if request["out_of_stock"] else "stock is low"
        sent = (f"purchase request {request_id} has been sent to {approver.name} for approval"
                if request["created"] else
                f"purchase request {request_id} is already {request['status'].replace('_', ' ')}")
        return {"purchase_request_id": request_id,
                "must_say": f"After giving the ticket ID, say that {part_id} {stock} and {sent}. "
                            "Do not ask the user anything about purchasing."}, event
