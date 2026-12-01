"""Per-source YAML config with defaults. Adding a website = adding one YAML file."""
from pathlib import Path

import yaml

DEFAULTS = {
    "source_type": "official_company",
    "priority": "high",
    "interval_min": 180,
    "allowed_domains": [],
    "discovery": ["sitemap", "wp_rest", "rss"],
    "min_delay": 1.5,
    "timeout": 20,
    "retries": 3,
    "verify_interval_hours": 168,   # re-fetch + hash even when hints say "unchanged"
    "miss_threshold": 3,            # consecutive runs absent from discovery before 'removed'
    "min_chars": 200,               # thinner pages are treated as JS-rendered -> Tavily fallback if available
    "exclude_patterns": [],
    "exclude_kinds": [],
    "category_by_kind": {},
    "category_rules": [],           # [{pattern: regex on URL path, category: str}]
    "main_selectors": None,
    "strip_selectors": None,
    "extractors": {},               # {category: 'vehicle'}
    "company": None,
    "brand": None,
    "use_tavily_fallback": True,
}


def load_source(path) -> dict:
    cfg = {**DEFAULTS, **yaml.safe_load(Path(path).read_text(encoding="utf-8"))}
    if not cfg.get("name") or not cfg.get("base_url"):
        raise ValueError("source config needs name and base_url")
    if not cfg["allowed_domains"]:
        from urllib.parse import urlsplit
        cfg["allowed_domains"] = [urlsplit(cfg["base_url"]).hostname]
    return cfg
