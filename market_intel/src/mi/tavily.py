"""Tavily client: optional fallback for discovery (map) and extraction (extract). Every call is logged to api_calls
with the credits Tavily reports (include_usage=true). Docs: https://docs.tavily.com/documentation/api-credits
(extract: 1 credit / 5 URLs basic, 2 / 5 advanced; map: 1 / 10 pages; failed URLs not billed)."""
import json
import os

import httpx

from mi.db import now

API = "https://api.tavily.com"


class Tavily:
    def __init__(self, con, run_id=None, api_key=None, transport=None, base=API):
        self.con, self.run_id, self.base = con, run_id, base
        self.key = api_key if api_key is not None else os.environ.get("TAVILY_API_KEY", "")
        self.client = httpx.Client(timeout=60, transport=transport)

    @property
    def enabled(self) -> bool:
        return bool(self.key)

    def _log(self, endpoint, n_urls, credits, ok, detail):
        self.con.execute("INSERT INTO api_calls(run_id,provider,endpoint,n_urls,credits,ok,detail,ts) VALUES(?,?,?,?,?,?,?,?)",
                         (self.run_id, "tavily", endpoint, n_urls, credits, int(ok), detail[:500], now()))

    def _post(self, endpoint, body, n_urls):
        if not self.enabled:
            raise RuntimeError("TAVILY_API_KEY not set")
        body = {**body, "include_usage": True}
        try:
            r = self.client.post(f"{self.base}/{endpoint}", json=body,
                                 headers={"Authorization": f"Bearer {self.key}"})
            data = r.json() if r.content else {}
            credits = (data.get("usage") or {}).get("credits")
            self._log(endpoint, n_urls, credits, r.status_code == 200, f"http {r.status_code}")
            if r.status_code != 200:
                return None
            return data
        except (httpx.HTTPError, ValueError) as e:
            self._log(endpoint, n_urls, None, False, f"{type(e).__name__}: {e}")
            return None

    def extract(self, urls: list[str], depth: str = "basic") -> dict:
        """Batch extract (Tavily accepts multiple URLs per call). Returns {url: raw_content} for successes."""
        out = {}
        for i in range(0, len(urls), 20):
            chunk = urls[i:i + 20]
            data = self._post("extract", {"urls": chunk, "extract_depth": depth, "format": "markdown"}, len(chunk))
            for item in (data or {}).get("results", []):
                out[item["url"]] = item.get("raw_content") or ""
        return out

    def map(self, url: str, limit: int = 100) -> list[str]:
        data = self._post("map", {"url": url, "limit": limit}, 1)
        return list((data or {}).get("results", []))

    def search(self, query: str, max_results: int = 5, exclude_domains=None, topic: str = "general") -> list[dict]:
        """Basic search (1 credit). Returns result dicts: url, title, content, score, published_date (if any)."""
        body = {"query": query, "search_depth": "basic", "max_results": max_results, "topic": topic}
        if exclude_domains:
            body["exclude_domains"] = list(exclude_domains)
        data = self._post("search", body, 1)
        return list((data or {}).get("results", []))
