"""Only provision limits and modalities verified for this exact provider ID."""
from dataclasses import dataclass
from http.client import HTTPSConnection
import json


@dataclass(frozen=True)
class Capability:
    context_tokens: int
    modalities: frozenset[str]


class RateRefused(Exception):
    """Provider explicitly refused inference with HTTP 429."""


class NebiusTransport:
    """Live only. The host supplies verified metadata and the matching token counter."""

    def __init__(self, api_key, verified_capabilities):
        self._key = api_key
        self._capabilities = dict(verified_capabilities)

    def _request(self, method, path, payload, timeout):
        conn = HTTPSConnection("api.tokenfactory.nebius.com", timeout=timeout)
        try:
            conn.request(method, "/v1/" + path,
                         body=None if payload is None else json.dumps(payload),
                         headers={"Authorization": "Bearer " + self._key,
                                  "Content-Type": "application/json"})
            response = conn.getresponse()
            if response.status == 429:
                raise RateRefused()
            if response.status != 200:
                raise ValueError("Provider request failed")
            return json.loads(response.read())
        finally:
            conn.close()

    def catalog(self, timeout):
        rows = self._request("GET", "models", None, timeout)["data"]
        return {row["id"]: self._capabilities[row["id"]] for row in rows
                if row["id"] in self._capabilities}

    def complete(self, payload, timeout):
        return self._request("POST", "chat/completions", payload, timeout)
