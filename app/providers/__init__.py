"""Provider registry.

A provider declares what it can supply (capabilities), for which markets, how far it can be
trusted, and the terms under which it is used. The extraction orchestrator asks the registry
for providers by capability + market, in priority order, so adding a provider means adding a
module here and an entry in config/providers.json - no screen changes.
"""
import json
import os

from ..db import ROOT

TRUST = {
    "exchange": "Official exchange",
    "regulator": "Regulator filing system",
    "issuer": "Issuer investor relations",
    "index-provider": "Index provider notice",
    "data-provider": "Established financial data provider",
    "press": "News publisher",
    "reference": "Secondary reference",
    "manual": "Manually verified import",
}


class Provider:
    id = ""
    name = ""
    trust = "data-provider"
    capabilities = ()          # quote, history, filings, figures, profile, leadership, ownership, index-level, index-history, membership, news, identity
    markets = ()               # EG SA AE US
    homepage = ""
    terms = ""
    languages = ("en",)

    def describe(self):
        return {
            "id": self.id, "name": self.name, "trust": self.trust, "trustLabel": TRUST.get(self.trust, self.trust),
            "capabilities": list(self.capabilities), "markets": list(self.markets), "homepage": self.homepage,
            "terms": self.terms, "languages": list(self.languages), "enabled": enabled(self.id),
        }


_REG = {}


def register(cls):
    inst = cls()
    _REG[inst.id] = inst
    return cls


def _cfg():
    p = os.path.join(ROOT, "config", "providers.json")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    return {}


def enabled(pid):
    c = _cfg().get("providers", {}).get(pid, {})
    return c.get("enabled", True)


def priority(capability, market):
    """Order from config/providers.json: {"priority": {"quote": {"EG": ["stockanalysis","yahoo"]}}}"""
    return _cfg().get("priority", {}).get(capability, {}).get(market)


def get(pid):
    return _REG.get(pid)


def for_capability(capability, market):
    cands = [p for p in _REG.values() if capability in p.capabilities and market in p.markets and enabled(p.id)]
    order = priority(capability, market)
    if order:
        cands.sort(key=lambda p: order.index(p.id) if p.id in order else 99)
    return cands


def all_providers():
    return [p.describe() for p in _REG.values()]


def load_all():
    from . import yahoo, stockanalysis, mubasher, sec, legacy_engine, egx_notices, wikipedia, feeds, issuer_pages, website  # noqa: F401
