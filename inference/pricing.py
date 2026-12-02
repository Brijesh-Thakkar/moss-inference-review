"""Price table from https://docs.moss.dev/docs/inference/models.md (prices as of 2026-11-05).

USD per 1M tokens. prompt_limit = max prompt tokens on the Moss key.
cache_write is None where the docs show "-" (no separate cache-write price).
"""

RETRIEVAL_USD = 0.50 / 1000  # per retrieval, every model (retrieval.md / pricing.md)

# model_id: (prompt_limit, input, cached_input, cache_write, output)
PRICES = {
    "moss/fastlane-1":                  (262_144, 0.25,  0.03,   None,  1.75),
    "openai/gpt-6-luna":                (128_000, 0.10,  0.01,   0.125, 0.50),
    "openai/gpt-6.1-terra":             (128_000, 1.00,  0.05,   1.25,  5.00),
    "openai/gpt-6.1-sol":               (128_000, 2.00,  0.10,   2.50,  10.00),
    "openai/gpt-6-astra":               (128_000, 10.00, 1.00,   12.50, 50.00),
    "anthropic/claude-haiku-5.5":       (64_000,  0.10,  0.01,   0.125, 0.50),
    "anthropic/claude-sonnet-5.5":      (128_000, 2.00,  0.10,   2.50,  10.00),
    "anthropic/claude-opus-5.5":        (128_000, 4.00,  0.20,   5.00,  20.00),
    "anthropic/claude-fable-5.1":       (128_000, 10.00, 0.25,   12.50, 50.00),
    "google/gemini-3.8-flash":          (128_000, 0.75,  0.075,  0.75,  3.75),
    "google/gemini-3.5-flash-lite":     (128_000, 0.30,  0.03,   0.30,  2.50),
    "google/gemini-4-argon":            (128_000, 2.00,  0.10,   2.00,  10.00),
    "z-ai/glm-5.3":                     (128_000, 0.084, 0.083,  None,  1.68),
    "z-ai/glm-5.3-flash":               (128_000, 0.18,  0.036,  None,  0.60),
    "moonshotai/kimi-k3":               (128_000, 0.29,  0.25,   None,  12.96),
    "deepseek/deepseek-v4.1-flash":     (128_000, 0.054, 0.0072, None,  0.60),
    "deepseek/deepseek-v4.1-flash-1017": (128_000, 0.18, 0.0036, None,  0.72),
    "minimax/minimax-m3.1-flash":       (128_000, 0.09,  0.009,  None,  0.36),
    "qwen/qwen3.8-flash":               (128_000, 0.18,  0.019,  None,  0.56),
}

# Documented alias (models.md): `moss` is a deprecated alias of moss/fastlane-1.
ALIASES = {"moss": "moss/fastlane-1"}

# Used when a reply names a model not in the table: price conservatively at the
# most expensive documented rates so the budget guard errs on the safe side.
FALLBACK = (128_000, 10.00, 1.00, 12.50, 50.00)


def price(model: str):
    model = ALIASES.get(model, model)
    return PRICES.get(model, FALLBACK), model in PRICES
