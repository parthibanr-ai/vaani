"""Tool declarations for Gemini Live and their server-side execution."""
import asyncio

from google.genai import types

from app import audit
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
          {"asset_id": ASSET, "title": S, "description": S,
           "priority": {"type": "string", "enum": LEVELS}},
          ["asset_id", "title", "priority"]),
    _decl("log_fault", "Propose a fault log entry. Needs spoken confirmation.",
          {"asset_id": ASSET, "symptom": S, "severity": {"type": "string", "enum": LEVELS}},
          ["asset_id", "symptom", "severity"]),
    _decl("update_record", "Propose a change to an asset record. Needs spoken confirmation.",
          {"asset_id": ASSET,
           "field": {"type": "string", "enum": list(records.EDITABLE_FIELDS)}, "value": S},
          ["asset_id", "field", "value"]),
    _decl("create_purchase_request", "Propose a purchase request. Needs spoken confirmation.",
          {"part_id": S, "quantity": {"type": "integer"}}, ["part_id", "quantity"]),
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
    "raise_ticket": lambda store, uid, a: ticketing.raise_ticket(
        store, uid, a["asset_id"], a["title"], a.get("description", ""), a["priority"]),
    "log_fault": lambda store, uid, a: records.log_fault(
        store, uid, a["asset_id"], a["symptom"], a["severity"]),
    "update_record": lambda store, uid, a: records.update_record(
        store, uid, a["asset_id"], a["field"], a["value"]),
    "create_purchase_request": lambda store, uid, a: inventory.create_purchase_request(
        store, uid, a["part_id"], a["quantity"]),
    "save_field_note": lambda store, uid, a: records.save_field_note(
        store, uid, a["asset_id"], a["issue"], a["fix"]),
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
    if "part_id" in args and store.get("stock", args["part_id"]) is None:
        return f"unknown part {args['part_id']}"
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
    if name == "create_purchase_request":
        return f"Purchase request for {args['quantity']} x {args['part_id']}"
    return f"Field tip for {where}: {args['issue']}. Fix: {args['fix']}"


class ToolRouter:
    """One per voice session."""

    def __init__(self, store, knowledge, user, emit):
        self.store, self.knowledge, self.user, self.emit = store, knowledge, user, emit
        self.gate = ConfirmationGate()
        self.low_stock: dict[str, str] = {}  # part_id -> name, seen in this session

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
                    f"In your first reply, mention the past case {', '.join(past)} in one sentence "
                    "(ID, equipment, when) if it concerns a similar fault.")
            return result

        if name == "check_stock":
            matches = inventory.check_stock(self.store, args["part"])
            self._audit("query", stock=args["part"], parts=[m["part_id"] for m in matches])
            self.low_stock.update({m["part_id"]: m["name"] for m in matches if m["low_stock"]})
            result = {"found": bool(matches), "parts": matches}
            if matches:
                result["must_say"] = " ".join(
                    f"{m['quantity']} x {m['part_id']} in stock at {m['plant']}."
                    + (f" Say clearly that this is LOW (reorder level {m['reorder_level']})."
                       if m["low_stock"] else "")
                    for m in matches)
            else:
                result["must_say"] = ("There is no stock record for this part. Say that. Do not "
                                      "say it is out of stock or unavailable.")
            return result

        pending = self.gate.propose(name, args, summarise(self.store, name, args))
        self._audit("proposed", tool=name, args=args, action_id=pending.id)
        await self.emit({"type": "pending", "action_id": pending.id, "summary": pending.summary})
        return {"status": "needs_confirmation", "action_id": pending.id,
                "summary": pending.summary,
                "message": "Nothing is written yet. Say this summary once, translated into the "
                           "session language, and ask for a yes."}

    async def _confirm(self, action_id):
        pending, verdict = await self.gate.take_by_voice(action_id)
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
        if not self.user.can(pending.tool):
            return {"error": "permission_denied"}
        result = EXECUTORS[pending.tool](self.store, self.user.id, pending.args)
        self._audit("executed", tool=pending.tool, args=pending.args, result=result, via=how)
        await self.emit({"type": "action_result", "action_id": pending.id,
                         "status": "done", "result": result})
        reply = {"status": "done", **result}
        if pending.tool == "raise_ticket" and self.low_stock and self.user.can("create_purchase_request"):
            parts = ", ".join(self.low_stock)
            reply["must_say"] = (f"After giving the ticket ID, say stock of {parts} is low and ask "
                                 "once whether to raise a purchase request.")
            self.low_stock.clear()
        return reply
