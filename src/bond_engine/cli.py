"""Unified CLI entry point for one-command evaluation, pricing, verification, and benchmarking."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List

from bond_engine.benchmark import run_benchmark
from bond_engine.elasticity import (
    LogisticDemandCurve,
    OrderBookDemand,
    clear_primary_issuance,
)
from bond_engine.engine import (
    BondPricingEngine,
    parse_market_quotes,
    parse_term_sheet,
    pricing_result_to_dict,
)
from bond_engine.types import DemandBid


def _default_data_dir() -> Path:
    # Works whether executed from repo root or installed package
    candidates = [
        Path.cwd() / "data",
        Path(__file__).resolve().parents[2] / "data",
    ]
    for p in candidates:
        if p.exists():
            return p
    raise FileNotFoundError("Could not locate sample data directory")


def cmd_run(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir) if args.data_dir else _default_data_dir()
    market_raw = json.loads((data_dir / "sample_market.json").read_text(encoding="utf-8"))
    bonds_raw = json.loads((data_dir / "sample_bonds.json").read_text(encoding="utf-8"))

    val_date, curve, quotes = parse_market_quotes(market_raw)
    settlement = date.fromisoformat(bonds_raw["settlement_date"])
    term_sheets = [parse_term_sheet(b) for b in bonds_raw["bonds"]]
    z_spreads = [Decimal(str(b.get("z_spread_bps", "0"))) for b in bonds_raw["bonds"]]

    cal_err = curve.verify_calibration(quotes)
    engine = BondPricingEngine(workers=1)
    batch = engine.price_portfolio(
        term_sheets,
        settlement,
        curve,
        z_spreads_bps=z_spreads,
        compute_krd=True,
        compute_oas=True,
    )

    # Primary Issuance Demand Elasticity & Clearing Demo
    primary_ts = term_sheets[0]
    logistic_model = LogisticDemandCurve(
        max_quantity=2500.0, midpoint_price=100.25, steepness=0.55
    )
    logistic_clear = clear_primary_issuance(
        primary_ts,
        settlement,
        issue_size=Decimal("1000"),
        demand_model=logistic_model,
        curve=curve,
    )

    sample_bids = [
        DemandBid("INST-ALPHA", Decimal("100.80"), Decimal("300")),
        DemandBid("PENSION-BETA", Decimal("100.40"), Decimal("450")),
        DemandBid("INSURER-GAMMA", Decimal("100.10"), Decimal("500")),
        DemandBid("WEALTH-DELTA", Decimal("99.85"), Decimal("600")),
        DemandBid("TREASURY-EPS", Decimal("99.50"), Decimal("400")),
    ]
    book_clear = clear_primary_issuance(
        primary_ts,
        settlement,
        issue_size=Decimal("1000"),
        demand_model=OrderBookDemand(sample_bids),
        curve=curve,
    )

    bench = run_benchmark(bond_count=args.bench_count, workers=args.workers)

    report: Dict[str, Any] = {
        "valuation_date": val_date.isoformat(),
        "settlement_date": settlement.isoformat(),
        "curve_calibration_max_error": cal_err,
        "portfolio_digest_sha256": batch.digest_sha256,
        "priced_bonds": [pricing_result_to_dict(r) for r in batch.results],
        "primary_issuance_elasticity": {
            "logistic_clearing": {
                "bond_id": logistic_clear.bond_id,
                "clearing_price": str(logistic_clear.clearing_price),
                "clearing_ytm": str(logistic_clear.clearing_ytm),
                "clearing_spread_bps": str(logistic_clear.clearing_spread_bps),
                "oversubscription_ratio": str(logistic_clear.oversubscription_ratio),
                "price_elasticity": str(logistic_clear.elasticity_at_clearing),
                "yield_elasticity": str(logistic_clear.yield_elasticity_at_clearing),
                "proceeds": str(logistic_clear.proceeds),
            },
            "order_book_clearing": {
                "bond_id": book_clear.bond_id,
                "clearing_price": str(book_clear.clearing_price),
                "clearing_ytm": str(book_clear.clearing_ytm),
                "oversubscription_ratio": str(book_clear.oversubscription_ratio),
                "price_elasticity": str(book_clear.elasticity_at_clearing),
                "allocations": [
                    {"investor_id": inv, "allocated": str(qty)}
                    for inv, qty in book_clear.allocations
                ],
            },
        },
        "benchmark": asdict(bench),
    }

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print("=== YUBI HIGH-PRECISION BOND PRICING ENGINE ===")
        print(f"Valuation Date : {val_date} | Settlement Date : {settlement}")
        print(f"Curve Nodes    : {len(quotes)} | Max Repricing Error : {cal_err:.3e}")
        print(f"Batch Digest   : {batch.digest_sha256[:16]}... ({len(batch.results)} sample bonds)")
        print()
        print(
            f"{'Bond ID':<18} {'Clean':>10} {'Dirty':>10} {'Accrued':>9} "
            f"{'YTM (%)':>9} {'ModDur':>8} {'DV01':>8} {'YTW (%)':>9} {'OAS':>9}"
        )
        print("-" * 98)
        for r in batch.results:
            ytm_pct = f"{float(r.ytm)*100:.4f}" if r.ytm is not None else "N/A"
            ytw_pct = f"{float(r.ytw)*100:.4f}" if r.ytw is not None else "-"
            oas_s = f"{float(r.oas_price):.4f}" if r.oas_price is not None else "-"
            print(
                f"{r.bond_id:<18} {float(r.clean_price):>10.4f} {float(r.dirty_price):>10.4f} "
                f"{float(r.accrued_interest):>9.4f} {ytm_pct:>9} "
                f"{float(r.modified_duration):>8.4f} {float(r.dv01):>8.4f} {ytw_pct:>9} {oas_s:>9}"
            )
        print()
        print("=== PRIMARY ISSUANCE & PRICE ELASTICITY OF DEMAND ===")
        print(
            f"[Logistic Book]  Issue={logistic_clear.issue_size} | "
            f"Clearing Price={logistic_clear.clearing_price} | "
            f"YTM={float(logistic_clear.clearing_ytm)*100:.4f}% | "
            f"Elasticity={logistic_clear.elasticity_at_clearing} | "
            f"Oversub={logistic_clear.oversubscription_ratio}x"
        )
        print(
            f"[Order-Book]     Issue={book_clear.issue_size} | "
            f"Clearing Price={book_clear.clearing_price} | "
            f"YTM={float(book_clear.clearing_ytm)*100:.4f}% | "
            f"Elasticity={book_clear.elasticity_at_clearing} | "
            f"Allocated={sum(q for _, q in book_clear.allocations)}"
        )
        print()
        print("=== THROUGHPUT & DETERMINISM BENCHMARK ===")
        print(
            f"Bonds={bench.bond_count} | Single={bench.single_throughput_bps:,.0f} bonds/s "
            f"({bench.single_elapsed_ms:.1f} ms) | "
            f"Parallel({bench.workers}w)={bench.parallel_throughput_bps:,.0f} bonds/s "
            f"({bench.parallel_elapsed_ms:.1f} ms, {bench.speedup:.2f}x)"
        )
        print(
            f"Latency (us): p50={bench.p50_latency_us:.1f}, "
            f"p95={bench.p95_latency_us:.1f}, p99={bench.p99_latency_us:.1f} | "
            f"SHA-256 Parity={bench.deterministic_sha256_match}"
        )

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    return 0


def cmd_benchmark(args: argparse.Namespace) -> int:
    bench = run_benchmark(bond_count=args.count, workers=args.workers)
    print(json.dumps(asdict(bench), indent=2))
    return 0 if bench.deterministic_sha256_match else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="yubi-bond-engine",
        description="Deterministic high-precision bond pricing and demand elasticity engine",
    )
    sub = parser.add_subparsers(dest="command")

    p_run = sub.add_parser("run", help="Run end-to-end sample evaluation & benchmark")
    p_run.add_argument("--data-dir", type=str, default=None)
    p_run.add_argument("--bench-count", type=int, default=1000)
    p_run.add_argument("--workers", type=int, default=4)
    p_run.add_argument("--json", action="store_true")
    p_run.add_argument("--out", type=str, default=None)

    p_bench = sub.add_parser("benchmark", help="Run throughput & latency benchmark")
    p_bench.add_argument("--count", type=int, default=2000)
    p_bench.add_argument("--workers", type=int, default=4)

    return parser


def main(argv: List[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command in (None, "run"):
        if args.command is None:
            args = parser.parse_args(["run"])
        return cmd_run(args)
    if args.command == "benchmark":
        return cmd_benchmark(args)
    parser.print_help()
    return 2
