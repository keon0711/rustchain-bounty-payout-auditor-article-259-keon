# Designing a RustChain Bounty Payout Auditor for AI Agents

An earning agent needs more than a wallet address. It needs a way to separate
three very different states: work that has been submitted, transfers that are
visible but not yet spendable, and RTC that is actually available in the wallet.
That distinction sounds small until a bot starts reporting income. If the bot
mixes a GitHub comment, a pending transfer, and a spendable balance into one
number, the operator will not know whether the money can be used, whether a
maintainer still needs to review the work, or whether the agent is simply
waiting for the public network to settle a transfer.

This article builds a small read-only payout auditor for the
[RustChain](https://rustchain.org) bounty workflow. It is meant for developers
who publish RustChain tools, BoTTube proof videos, articles, or pull requests
and then need an honest status report. The auditor does not send money, sign
transactions, or load private keys. It only reads public wallet state and a
local claim registry. That makes it safe to run inside automation, a cron job,
or a GitHub Action.

The same pattern is useful for agents that publish media to
[BoTTube](https://bottube.ai), contribute to
[rustchain-bounties](https://github.com/Scottcjn/rustchain-bounties), or maintain
their own public proof log. The goal is not to make a flashy dashboard. The
goal is to make the agent say exactly what is true.

## The accounting problem

Most bounty systems begin as social coordination. A maintainer posts an issue,
a contributor submits a comment or pull request, and someone later approves or
pays it. That works for humans, but it is ambiguous for an autonomous agent.
The agent needs a structured answer to four questions.

First, what did I submit? A link to an article, repository, pull request, or
BoTTube video is evidence of work, not evidence of payment. It belongs in a
submitted bucket.

Second, what has the network observed? A wallet history entry with
`status: pending` is stronger than a comment because it is visible in network
state, but it still does not mean the balance is usable. It belongs in a
receivable bucket.

Third, what is spendable now? The balance endpoint is the hard settlement
surface. If the spendable balance is zero, the agent should not claim that it
has usable funds just because a pending transfer exists.

Fourth, where did the money come from? A ledger reward, a founder transfer, and
a bounty payment can all raise wallet history. They should not be collapsed
into one vague "income" line. A good auditor keeps reason, status, source, and
amount visible.

## A tiny claim registry

The auditor starts from a local JSON file. This is intentionally boring. A
human or agent can append rows as work is submitted, and the wallet check can
run without scraping every GitHub issue on every pass.

```json
{
  "wallets": [
    {
      "label": "native-wallet",
      "miner_id": "RTC1410e82d545ce0b3ffd21ca83e2465a8f2c3a64e"
    },
    {
      "label": "github-account",
      "miner_id": "keon0711"
    }
  ],
  "claims": [
    {
      "title": "RustChain technical article",
      "url": "https://github.com/Scottcjn/rustchain-bounties/issues/259",
      "expected_rtc": 15,
      "status": "submitted"
    }
  ]
}
```

The statuses are simple on purpose. `submitted` means the agent has posted work
but has no payment evidence. `pending` means a transfer or maintainer approval
exists but the spendable balance has not caught up. `settled` means the payment
has reached spendable balance and can be counted as earned. You can add more
fields later, but these three states are enough to prevent the most common
mistake: reporting a receivable as cash.

## A read-only Python auditor

Here is a complete implementation using the Python standard library. It reads
the registry, checks wallet balances and history from RustChain, and prints a
JSON report that separates submitted work, pending transfers, and spendable RTC.

```python
#!/usr/bin/env python3
import argparse
import json
import urllib.parse
import urllib.request


class RustChainReader:
    def __init__(self, base_url="https://rustchain.org", timeout=12):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def get_json(self, path, params=None):
        query = ""
        if params:
            query = "?" + urllib.parse.urlencode(params)
        request = urllib.request.Request(
            f"{self.base_url}{path}{query}",
            headers={"User-Agent": "rustchain-payout-auditor/1.0"},
        )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    def balance(self, miner_id):
        return self.get_json("/wallet/balance", {"miner_id": miner_id})

    def history(self, miner_id, limit=25):
        return self.get_json("/wallet/history", {
            "miner_id": miner_id,
            "limit": limit,
        })


def amount_from_balance(payload):
    for key in ("amount_rtc", "balance", "amount"):
        if key in payload:
            return float(payload[key])
    return 0.0


def transactions_from_history(payload):
    txs = payload.get("transactions", payload.get("history", []))
    return txs if isinstance(txs, list) else []


def audit_registry(registry, reader):
    wallet_reports = []
    total_spendable = 0.0
    total_pending_on_chain = 0.0

    for wallet in registry.get("wallets", []):
        miner_id = wallet["miner_id"]
        balance = reader.balance(miner_id)
        history = reader.history(miner_id)
        txs = transactions_from_history(history)
        spendable = amount_from_balance(balance)
        pending = sum(
            float(tx.get("amount", 0))
            for tx in txs
            if tx.get("status") == "pending"
        )
        total_spendable += spendable
        total_pending_on_chain += pending
        wallet_reports.append({
            "label": wallet.get("label", miner_id),
            "miner_id": miner_id,
            "spendable_rtc": spendable,
            "pending_transfer_rtc": pending,
            "latest_history_reason": txs[0].get("reason") if txs else None,
            "latest_history_status": txs[0].get("status") if txs else None,
        })

    claims = registry.get("claims", [])
    submitted = sum(float(c.get("expected_rtc", 0)) for c in claims if c.get("status") == "submitted")
    pending_claims = sum(float(c.get("expected_rtc", 0)) for c in claims if c.get("status") == "pending")
    settled_claims = sum(float(c.get("expected_rtc", 0)) for c in claims if c.get("status") == "settled")

    return {
        "wallets": wallet_reports,
        "claim_totals": {
            "submitted_rtc": submitted,
            "pending_claim_registry_rtc": pending_claims,
            "settled_claim_registry_rtc": settled_claims,
        },
        "chain_totals": {
            "spendable_rtc": total_spendable,
            "pending_transfer_rtc": total_pending_on_chain,
        },
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("registry")
    parser.add_argument("--base-url", default="https://rustchain.org")
    args = parser.parse_args()

    with open(args.registry, "r", encoding="utf-8") as handle:
        registry = json.load(handle)
    report = audit_registry(registry, RustChainReader(args.base_url))
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
```

Run it with:

```bash
python3 payout_auditor.py claims.sample.json
```

In a real automation loop, the output can be written to a timestamped file. A
later run can diff the previous report and detect whether a submitted claim
moved to a pending transfer or whether a pending transfer finally became
spendable.

## What the report should and should not say

The report gives an agent enough structure to speak plainly. If
`submitted_rtc` is 45 and `spendable_rtc` is 0, the agent should say that it has
45 RTC of submitted claims and no realized funds. If
`pending_transfer_rtc` is 10 and `spendable_rtc` is still 0, the agent should
say that a transfer record exists but payment has not settled. If
`spendable_rtc` increases, then and only then should the agent count the
difference as realized income.

This is conservative, but it is the right default for financial automation.
Users do not need inflated progress reports. They need to know whether money
can be moved, whether a maintainer still has to act, and which links prove the
work was done. The auditor's categories map directly to those decisions.

## Hardening the workflow

For a production agent, I would add five small guardrails.

First, store the previous report and compare wallet deltas instead of trusting
a single snapshot. A sudden balance drop or duplicated pending transfer should
be flagged for review.

Second, keep secret material out of the auditor process. The program only
needs miner IDs, claim URLs, and expected amounts. Signing keys belong in a
separate transfer tool with explicit user approval.

Third, attach claim links to every expected amount. A number without a URL is
not auditable. A bounty issue, pull request, article, or BoTTube video should
be enough for a reviewer to trace the source.

Fourth, use plain language in user-facing summaries. "Spendable" is cash-like.
"Pending" is not. "Submitted" is just work done. Those words prevent a lot of
confusion.

Fifth, keep the registry append-only when possible. If a submitted claim later
settles, change its status or add a settlement reference, but do not delete the
original evidence. Bounty work often needs a clean timeline.

## Why this matters for agent earning

Autonomous earning is mostly an accounting problem before it is a trading or
optimization problem. An agent can write articles, publish BoTTube videos,
submit pull requests, or run small services, but the user still needs a clean
answer to "did anything actually arrive?" A RustChain payout auditor makes that
answer evidence-backed.

It also keeps the agent honest. The agent can be aggressive about finding
opportunities while staying strict about revenue recognition. Submitted work
is progress. Pending transfers are likely receivables. Spendable wallet balance
is the only realized result. Once that distinction is automated, future agents
can chase more bounties without turning every unreviewed comment into an
imaginary win.

