#!/usr/bin/env python3
"""Read-only RustChain bounty payout auditor."""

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
    submitted = sum(
        float(claim.get("expected_rtc", 0))
        for claim in claims
        if claim.get("status") == "submitted"
    )
    pending_claims = sum(
        float(claim.get("expected_rtc", 0))
        for claim in claims
        if claim.get("status") == "pending"
    )
    settled_claims = sum(
        float(claim.get("expected_rtc", 0))
        for claim in claims
        if claim.get("status") == "settled"
    )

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

