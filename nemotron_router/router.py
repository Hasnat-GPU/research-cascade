"""The controller claims operation_id before invoke and persists the outcome.

usage_sink(operation_id, event-or-None) receives a contracts JSON record,
or None for unknown usage. Scope the sink and deadline to the active run.
count_tokens(payload) includes chat framing, schema and image tokens.
"""
from datetime import UTC, datetime
from time import monotonic
from uuid import UUID, uuid5

from contracts.prompt_prefixes import ROLE_PREFIXES
from contracts.schemas import (NanoExtractionResult, SuperVLTableRow,
                               UltraSynthesisSection, UsageCreditEvent)
from .capabilities import RateRefused


class RouterError(Exception):
    """Safe host-facing failure."""


TYPES = {"nano": NanoExtractionResult, "super_vl": SuperVLTableRow,
         "ultra": UltraSynthesisSection}


class Router:
    def __init__(self, models, transport, usage_sink, count_tokens, *,
                 deadline, max_tokens=1024):
        self.models = dict(models)
        self.transport = transport
        self.usage_sink = usage_sink
        self.count_tokens = count_tokens
        self.deadline = deadline  # absolute monotonic time from controller
        self.max_tokens = max_tokens

    def remaining(self):
        seconds = self.deadline - monotonic()
        if seconds <= 0:
            raise RouterError("Attempt deadline expired")
        return seconds

    def invoke(self, role, messages, output_type, *, run_id, operation_id):
        try:
            return self._invoke(role, messages, output_type, UUID(str(run_id)), operation_id)
        except RouterError:
            raise
        except Exception:
            pass
        raise RouterError("Invalid request, unavailable dependency or invalid provider response")

    def _invoke(self, role, messages, output_type, run_id, operation_id):
        if TYPES.get(role) is not output_type or not operation_id:
            raise RouterError("Invalid role, schema or operation ID")
        model = self.models[role]
        cap = self.transport.catalog(self.remaining())[model]
        prefix = {"role": "system", "content": ROLE_PREFIXES[role]}
        chat = list(messages)
        if chat[:1] == [prefix]:
            chat = chat[1:]
        required = {"text", "image"} if role == "super_vl" else {"text"}
        for msg in chat:
            if msg["role"] not in ("user", "assistant") or set(msg) != {"role", "content"}:
                raise RouterError("Unexpected message")
            if isinstance(msg["content"], str):
                continue
            for part in msg["content"]:
                required.add({"image_url": "image", "text": "text"}[part["type"]])
        if not required <= cap.modalities:
            raise RouterError("Unsupported input modality")
        payload = dict(model=model, messages=[prefix, *chat], max_tokens=self.max_tokens,
                       response_format={"type": "json_schema", "json_schema": {
                           "name": output_type.__name__, "schema": output_type.model_json_schema()}})
        tokens = self.count_tokens(payload)
        if type(tokens) is not int or tokens < 0 or self.max_tokens < 1 or tokens + self.max_tokens > cap.context_tokens:
            raise RouterError("Unverified or insufficient context capacity")
        for attempt in range(2):
            timeout = self.remaining()
            try:
                reply = self.transport.complete(payload, timeout)
                break
            except RateRefused:
                if attempt:
                    raise RouterError("Rate refusal")
            except Exception:
                self.usage_sink(operation_id, None)
                raise RouterError("Inference outcome unknown") from None
        try:
            usage = reply["usage"]
            event = UsageCreditEvent(event_id=uuid5(run_id, str(operation_id)), run_id=run_id,
                                     observed_at=datetime.now(UTC), model_id=reply["model"],
                                     input_tokens=usage["prompt_tokens"],
                                     output_tokens=usage["completion_tokens"],
                                     cached_tokens=(usage.get("prompt_tokens_details") or {}).get("cached_tokens"))
        except Exception:
            self.usage_sink(operation_id, None)
            raise RouterError("Provider usage unavailable") from None
        self.usage_sink(operation_id, event.model_dump(mode="json"))
        self.remaining()
        if reply["model"] != model:
            raise RouterError("Unexpected executing model")
        return output_type.model_validate_json(reply["choices"][0]["message"]["content"])

