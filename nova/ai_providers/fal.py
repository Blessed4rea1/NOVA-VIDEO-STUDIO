from __future__ import annotations

import time

from .base import AIProviderError, AIVideoProvider


class FalProvider(AIVideoProvider):
    """fal.ai (https://fal.ai) - hosted video models through a queue API.

    Billing: prepaid credits, priced per generated video or per second depending on the
    model. Check the model page for price, licence and watermark terms. Key: FAL_KEY in .env.
    """

    name = "fal"
    env_keys = ("FAL_KEY", "FAL_API_KEY")
    notes = "Prepaid credits; price and licence vary by model - check the model page."
    api = "https://queue.fal.run"

    def _headers(self) -> dict:
        return {"Authorization": "Key %s" % self.api_key(), "Content-Type": "application/json"}

    def _run(self, model_input: dict) -> str:
        import requests

        resp = requests.post("%s/%s" % (self.api, self.model), json=model_input, headers=self._headers(), timeout=60)
        if resp.status_code >= 300:
            raise AIProviderError("fal rejected the request (HTTP %d): %s"
                                  % (resp.status_code, self._redact(resp.text[:300])))
        job = resp.json()
        status_url, result_url = job.get("status_url"), job.get("response_url")
        if not status_url or not result_url:
            raise AIProviderError("fal response did not include queue URLs")
        deadline = time.time() + self.timeout
        while True:
            if time.time() > deadline:
                raise AIProviderError("fal request timed out")
            st = requests.get(status_url, headers=self._headers(), timeout=60).json()
            if st.get("status") == "COMPLETED":
                break
            if st.get("status") in ("FAILED", "ERROR"):
                raise AIProviderError("fal job failed: %s" % str(st)[:300])
            time.sleep(5)
        result = requests.get(result_url, headers=self._headers(), timeout=60).json()
        video = result.get("video") or (result.get("videos") or [None])[0]
        url = video.get("url") if isinstance(video, dict) else video
        if not url:
            raise AIProviderError("fal returned no video URL")
        return str(url)
