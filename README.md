# model-prices
Public list of AI model API prices, read by GaugeGlass

**https://prices.mangostruck.com/v1/models.json**

The file lists what Anthropic charges for each Claude model on its API. Anyone may read it. It needs no key, and
the address will not change.

## The file

```json
{
  "checked": "2026-12-25",
  "models": {
    "claude-opus-5-6": [
      {
        "cacheRead": 0.2,
        "cacheWrite1h": 8,
        "cacheWrite5m": 5,
        "fast": 2,
        "input": 4,
        "output": 20
      }
    ]
  },
  "revised": "2026-12-25",
  "schema": 1
}
```

- Prices are US dollars per million tokens. All five are always written out.
- `fast` multiplies all five in fast mode. A model without fast mode has no `fast`.
- `longPrompt` holds the five prices for a request whose prompt is over `over` tokens. The whole request pays them.
- Each model has a list of prices, oldest first. The first covers all earlier usage. Each later one has a `from`
  date and applies from 00:00 UTC that day.
- `revised` is the newest date of any price here, and it never goes back. `checked` is the day the list was last
  confirmed.
- A model is never removed, because older usage still needs its price.

In this repository each model has its own file, `prices/<model id>.json`, with its own `revised`. The published
`revised` is the newest of them. So a pull request that is merged after a newer model was published changes a price
without moving that date. `build.py` checks every file against the rules in `pricelib/rules.py` and joins them. One
bad file stops the build, and the list already online stays.

## The scheduled job

Every 6 hours `.github/workflows/prices.yml` compares the prices here with
[Anthropic's pricing page](https://platform.claude.com/docs/en/about-claude/pricing). It publishes a new model by
itself only when LiteLLM's public list has the same prices. For anything else it opens a pull request:

- **Merging it** publishes the price. Check it on Anthropic's page first. You can edit the file before you merge.
- **Closing it** turns the change down. It is not proposed again unless that model's published price has changed
  since.

GitHub sends an email when a run fails. The job that failed says what to do:

- **`check`**: Anthropic's page or LiteLLM's list changed, or could not be reached. The published prices stand. If
  the next run fails too, its message says what `pricelib/sources.py` could not read.
- **`publish`**: a change did not go through. Its message says which. The next run tries it again.
- **`live`**: the address does not serve what is on `main`. Look at Cloudflare's last build, then at the domain, then
  at its bot settings.

## Correcting a wrong price

1. Open that model's file in `prices/` and put the right price in.
2. Set its `revised` to today, or to the published `revised` if that is later.

GitHub's Revert button alone is not enough. It brings the old date back, and every Mac that took the wrong price
would refuse the fix as older. Never delete a model's file either. The tests fail on both mistakes and say which
date to set.

## Running the checks

They need Python 3.12 or later and nothing else:

```
python3 -m unittest discover -s tests
python3 build.py --out out
python3 follows.py --base "$(git merge-base origin/main HEAD)"
```
