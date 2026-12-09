from __future__ import annotations

import time

from .base import AIProviderError, AIVideoProvider


class ReplicateProvider(AIVideoProvider):
    """Replicate (https://replicate.com) - runs many hosted video models.

    Billing: pay-as-you-go per second of GPU time or per output, depending on the model.
    Check the model page for current price, licence (some models are non-commercial)
    and output limits before enabling. Key: REPLICATE_API_TOKEN in .env.
    """

    name = "replicate"
    env_keys = ("REPLICATE_API_TOKEN",)
    notes = "Pay-per-use; pricing and licence differ per model - check the model page."
    api = "https://api.replicate.com/v1"

    def _headers(self) -> dict:
        return {"Authorization": "Bearer %s" % self.api_key(), "Content-Type": "application/json"}

    def _run(self, model_input: dict) -> str:
        import requests

        if ":" in self.model:  # owner/name:version
            url, body = self.api + "/predictions", {"version": self.model.split(":", 1)[1], "input": model_input}
        else:
            url, body = self.api + "/models/%s/predictions" % self.model, {"input": model_input}
        resp = requests.post(url, json=body, headers=self._headers(), timeout=60)
        if resp.status_code >= 300:
            raise AIProviderError("Replicate rejected the request (HTTP %d): %s"
                                  % (resp.status_code, self._redact(resp.text[:300])))
        pred = resp.json()
        deadline = time.time() + self.timeout
        while pred.get("status") not in ("succeeded", "failed", "canceled"):
            if time.time() > deadline:
                raise AIProviderError("Replicate prediction timed out")
            time.sleep(5)
            poll = requests.get(pred["urls"]["get"], headers=self._headers(), timeout=60)
            pred = poll.json()
        if pred.get("status") != "succeeded":
            raise AIProviderError("Replicate prediction %s: %s" % (pred.get("status"), str(pred.get("error"))[:300]))
        output = pred.get("output")
        if isinstance(output, list):
            output = output[0] if output else None
        if isinstance(output, dict):
            output = output.get("video") or output.get("url")
        if not output or not str(output).startswith("http"):
            raise AIProviderError("Replicate returned no video URL")
        return str(output)
