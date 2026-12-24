"""Dated USD model rate table and shared API cost estimator for pull requests and the board.

Rate sources (checked October 2026):
- Anthropic Claude API pricing: https://claude.com/pricing
- OpenAI API pricing: https://openai.com/api/pricing/
- Google Gemini API pricing: https://ai.google.dev/gemini-api/docs/pricing

Reasoning tokens are billed inside output_tokens by all providers and are not added twice.
When a provider reports cache writes without a 5-minute / 1-hour duration split, Forge prices
those tokens at the 5-minute rate and flags the estimate as using the fallback.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any

ANTHROPIC_SOURCE = "https://claude.com/pricing"
OPENAI_SOURCE = "https://openai.com/api/pricing/"
GEMINI_SOURCE = "https://ai.google.dev/gemini-api/docs/pricing"
EFFECTIVE_2026_10_01 = "2026-10-01"
MILLION = Decimal(1_000_000)

# Deliberate aliases only; no prefix or fuzzy matching.
ALIASES: dict[str, str] = {
    "opus": "claude-opus-5-6",
    "sonnet": "claude-sonnet-5-6",
    "haiku": "claude-haiku-5-5",
}


def _rate(
    effective_date: str,
    source: str,
    uncached_input: str,
    cache_read: str,
    cache_write_5m: str,
    cache_write_1h: str,
    output: str,
) -> dict[str, Any]:
    return {
        "effective_date": effective_date,
        "source": source,
        "uncached_input": Decimal(uncached_input),
        "cache_read": Decimal(cache_read),
        "cache_write_5m": Decimal(cache_write_5m),
        "cache_write_1h": Decimal(cache_write_1h),
        "output": Decimal(output),
    }


RATES: dict[str, tuple[dict[str, Any], ...]] = {
    # Anthropic Claude models (https://claude.com/pricing)
    "claude-fable-5-2": (
        _rate(EFFECTIVE_2026_10_01, ANTHROPIC_SOURCE, "8.00", "0.20", "10.00", "16.00", "40.00"),
    ),
    "claude-mythos-5-2": (
        _rate(EFFECTIVE_2026_10_01, ANTHROPIC_SOURCE, "8.00", "0.20", "10.00", "16.00", "40.00"),
    ),
    "claude-opus-5-6": (
        _rate(EFFECTIVE_2026_10_01, ANTHROPIC_SOURCE, "4.00", "0.20", "5.00", "8.00", "20.00"),
    ),
    "claude-opus-5-5": (
        _rate(EFFECTIVE_2026_10_01, ANTHROPIC_SOURCE, "4.00", "0.20", "5.00", "8.00", "20.00"),
    ),
    "claude-sonnet-5-6": (
        _rate(EFFECTIVE_2026_10_01, ANTHROPIC_SOURCE, "2.00", "0.10", "2.50", "4.00", "10.00"),
    ),
    "claude-sonnet-5-5": (
        _rate(EFFECTIVE_2026_10_01, ANTHROPIC_SOURCE, "2.00", "0.10", "2.50", "4.00", "10.00"),
    ),
    "claude-haiku-5-5": (
        _rate(EFFECTIVE_2026_10_01, ANTHROPIC_SOURCE, "0.10", "0.01", "0.125", "0.20", "0.50"),
    ),
    # OpenAI models (https://openai.com/api/pricing/, short-context standard tier)
    "gpt-6.3-astra": (
        _rate(EFFECTIVE_2026_10_01, OPENAI_SOURCE, "8.00", "0.40", "10.00", "10.00", "40.00"),
    ),
    "gpt-6.1-terra": (
        _rate(EFFECTIVE_2026_10_01, OPENAI_SOURCE, "1.00", "0.05", "1.25", "1.25", "5.00"),
    ),
    "gpt-6.1-sol": (
        _rate(EFFECTIVE_2026_10_01, OPENAI_SOURCE, "2.00", "0.10", "2.50", "2.50", "10.00"),
    ),
    "gpt-6.2-sol": (
        _rate(EFFECTIVE_2026_10_01, OPENAI_SOURCE, "2.00", "0.10", "2.50", "2.50", "10.00"),
    ),
    "gpt-6-luna": (
        _rate(EFFECTIVE_2026_10_01, OPENAI_SOURCE, "0.10", "0.01", "0.125", "0.125", "0.50"),
    ),
    "gpt-5": (
        _rate(EFFECTIVE_2026_10_01, OPENAI_SOURCE, "1.25", "0.125", "1.25", "1.25", "10.00"),
    ),
    "gpt-4.1": (
        _rate(EFFECTIVE_2026_10_01, OPENAI_SOURCE, "2.00", "0.50", "2.00", "2.00", "8.00"),
    ),
    # Google Gemini models (https://ai.google.dev/gemini-api/docs/pricing, standard global tier)
    "gemini-4-neon": (
        _rate(EFFECTIVE_2026_10_01, GEMINI_SOURCE, "3.00", "0.15", "3.00", "3.00", "15.00"),
    ),
    "gemini-helium": (
        _rate(EFFECTIVE_2026_10_01, GEMINI_SOURCE, "1.50", "0.075", "1.50", "1.50", "7.50"),
    ),
}


def resolve_model(model: str | None) -> str | None:
    """Resolve an exact model ID or deliberate alias without guessing."""
    if not isinstance(model, str):
        return None
    name = model.strip()
    if not name:
        return None
    if name in RATES:
        return name
    return ALIASES.get(name)


def lookup_rate(model: str | None, price_date: str | None = None) -> dict[str, Any] | None:
    """Return the applicable dated rate entry for model as of price_date (YYYY-MM-DD), else None."""
    canonical = resolve_model(model)
    if canonical is None:
        return None
    entries = RATES[canonical]
    day = price_date[:10] if isinstance(price_date, str) and len(price_date) >= 10 else None
    if day is None:
        chosen = max(entries, key=lambda entry: entry["effective_date"])
    else:
        eligible = [entry for entry in entries if entry["effective_date"] <= day]
        # When an older run predates the first recorded rate snapshot, do not invent a price.
        if not eligible:
            return None
        chosen = max(eligible, key=lambda entry: entry["effective_date"])
    return {"model": canonical, **chosen}


def _int_token(tokens: dict[str, Any], field: str) -> int:
    value = tokens.get(field)
    return value if type(value) is int and value >= 0 else 0


def estimate_cost(
    groups: list[dict[str, Any]],
    *,
    has_legacy_unknown: bool = False,
    include_non_api: bool = False,
) -> dict[str, Any]:
    """Price grouped usage rows into a single USD estimate with explicit completeness status.

    Each group has model, activity, billing, price_date, attempts, unknown_attempts, and tokens.
    When include_non_api=True, plan and unknown-billing runs with known rates are priced at
    standard API rates to produce an API-equivalent estimate.
    """
    total_usd = Decimal(0)
    priced_any = False
    has_plan = False
    cache_write_fallback = False
    total_attempts = 0
    unknown_attempts = 0
    api_attempts = 0
    plan_attempts = 0
    unpriced_attempts = 0
    unknown_billing_attempts = 0
    unpriced_models: set[str] = set()
    price_dates: set[str] = set()
    sources: set[str] = set()

    for group in groups:
        attempts = group.get("attempts") if type(group.get("attempts")) is int else 0
        missing = group.get("unknown_attempts") if type(group.get("unknown_attempts")) is int else 0
        billing = group.get("billing") or "unknown"
        model = group.get("model")
        tokens = group.get("tokens") if isinstance(group.get("tokens"), dict) else {}
        total_attempts += attempts
        unknown_attempts += missing

        if billing == "plan":
            has_plan = True
            plan_attempts += attempts
            if not include_non_api:
                continue
        elif billing != "api_key":
            unknown_billing_attempts += attempts
            if not include_non_api:
                continue
        else:
            api_attempts += attempts
        rate = lookup_rate(model, group.get("price_date"))
        if rate is None:
            unpriced_attempts += attempts
            unpriced_models.add(model if isinstance(model, str) and model.strip() else "unknown")
            continue

        uncached = _int_token(tokens, "uncached_input_tokens")
        cache_read = _int_token(tokens, "cache_read_tokens")
        write_5m = _int_token(tokens, "cache_write_5m_tokens")
        write_1h = _int_token(tokens, "cache_write_1h_tokens")
        write_unspec = _int_token(tokens, "cache_write_tokens")
        output = _int_token(tokens, "output_tokens")
        has_measured_bucket = any(
            type(tokens.get(field)) is int
            for field in (
                "uncached_input_tokens",
                "cache_read_tokens",
                "cache_write_5m_tokens",
                "cache_write_1h_tokens",
                "cache_write_tokens",
                "output_tokens",
            )
        )
        if not has_measured_bucket:
            continue

        if write_unspec > 0:
            cache_write_fallback = True
        cost = (
            Decimal(uncached) * rate["uncached_input"]
            + Decimal(cache_read) * rate["cache_read"]
            + Decimal(write_5m + write_unspec) * rate["cache_write_5m"]
            + Decimal(write_1h) * rate["cache_write_1h"]
            + Decimal(output) * rate["output"]
        ) / MILLION
        total_usd += cost
        priced_any = True
        price_dates.add(rate["effective_date"])
        sources.add(rate["source"])

    incomplete = (
        has_legacy_unknown
        or unknown_attempts > 0
        or unpriced_attempts > 0
        or (not include_non_api and unknown_billing_attempts > 0)
    )

    if priced_any:
        status = "partial" if incomplete else "complete"
        usd: float | None = float(round(total_usd, 6))
    elif (
        not include_non_api
        and has_plan
        and api_attempts == 0
        and unknown_billing_attempts == 0
        and not has_legacy_unknown
    ):
        status = "on_plan"
        usd = None
    else:
        status = "unavailable"
        usd = None

    result: dict[str, Any] = {
        "status": status,
        "usd": usd,
        "currency": "USD",
        "has_plan": has_plan,
        "cache_write_fallback": cache_write_fallback,
        "attempts": total_attempts,
        "unknown_attempts": unknown_attempts,
        "api_attempts": api_attempts,
        "plan_attempts": plan_attempts,
        "unpriced_attempts": unpriced_attempts,
        "unknown_billing_attempts": unknown_billing_attempts,
        "incomplete_history": has_legacy_unknown,
        "unpriced_models": sorted(unpriced_models),
        "price_dates": sorted(price_dates),
        "sources": sorted(sources),
    }
    result["display"] = format_cost(result)
    return result


def _format_usd(amount: float) -> str:
    if 0 < amount < 0.01:
        return f"${amount:.4f}"
    return f"${amount:,.2f}"


def format_cost(estimate: dict[str, Any]) -> str:
    """Format an estimate dict for plain-English display in pull requests and on the board."""
    status = estimate.get("status")
    usd = estimate.get("usd")
    notes: list[str] = []
    if estimate.get("cache_write_fallback"):
        notes.append("unspecified cache writes priced at 5-minute rate")
    if estimate.get("has_plan") and status in ("complete", "partial"):
        notes.append("plan runs on plan")
    if estimate.get("unpriced_models"):
        notes.append("unpriced model: " + ", ".join(estimate["unpriced_models"]))
    if estimate.get("unknown_billing_attempts"):
        notes.append("some runs have unknown billing")
    if estimate.get("unknown_attempts"):
        notes.append("some runs have missing tokens")
    if estimate.get("incomplete_history"):
        notes.append("earlier history is incomplete")

    if status == "on_plan":
        return "on plan"
    if status == "complete" and usd is not None:
        base = f"{_format_usd(usd)} estimated API cost"
        return f"{base} ({'; '.join(notes)})" if notes else base
    if status == "partial" and usd is not None:
        base = f"{_format_usd(usd)} partial estimated API cost"
        return f"{base} ({'; '.join(notes)})" if notes else base
    if estimate.get("has_plan"):
        return "on plan; API cost unavailable"
    return "unavailable"
