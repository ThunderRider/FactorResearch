#!/usr/bin/env python3
"""从 RQData 拉取紧凑的 PIT 数据并落成 parquet（data/curated/rq_pit/）。

三类：
  1) financials_pit.parquet  — get_pit_financials_ex(statements='all')，保留 info_date/if_adjusted，
                              可做严格 PIT（按 info_date 截断）
  2) daily_extras.parquet    — get_price 的 prev_close / limit_up / limit_down / num_trades
  3) open_auction.parquet    — get_open_auction_info 的 open / volume / total_turnover（9:25 可知）

体积控制：全部 float32（价格/金额），对象列转 category；zstd 压缩。
"""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pandas as pd
import rqdatac
import yaml

REPO = next(p for p in Path(__file__).resolve().parents if (p / "src" / "factorlab").is_dir())
OUT = REPO / "data" / "curated" / "rq_pit"
OUT.mkdir(parents=True, exist_ok=True)
CFG = yaml.safe_load(open("/home/pl_ubuntu/my_quantproject/wpqc_factor/config.yaml", encoding="utf-8"))

START, END = "2023-06-01", "2026-12-14"
Q0, Q1 = "2022q1", "2026q3"
FIN_FIELDS = ["revenue", "net_profit", "net_profit_parent_company", "total_assets",
              "total_equity", "total_liabilities", "gross_profit",
              "cash_flow_from_operating_activities", "basic_earnings_per_share",
              "selling_expense", "ga_expense", "financing_expense", "r_n_d"]
CHUNK = 400


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def chunks(seq, n):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def main():
    rqdatac.init(username=CFG["rq_api"]["license"], password=CFG["rq_api"]["key"])
    inst = rqdatac.all_instruments(type="CS", market="cn")
    ids = inst["order_book_id"].tolist()
    log(f"CS instruments: {len(ids)}")

    # ---- 1) PIT 财务 ----
    fn = OUT / "financials_pit.parquet"
    if not fn.exists():
        parts = []
        for i, ch in enumerate(chunks(ids, CHUNK)):
            r = rqdatac.get_pit_financials_ex(ch, FIN_FIELDS, Q0, Q1, statements="all")
            if r is not None and len(r):
                parts.append(r.reset_index())
            if i % 3 == 0:
                log(f"  financials chunk {i}/{len(ids)//CHUNK}")
        f = pd.concat(parts, ignore_index=True)
        f["order_book_id"] = f["order_book_id"].astype("category")
        f["quarter"] = f["quarter"].astype("category")
        for c in FIN_FIELDS:
            f[c] = pd.to_numeric(f[c], errors="coerce").astype("float32")
        f["info_date"] = pd.to_datetime(f["info_date"])
        f["rice_create_tm"] = pd.to_datetime(f["rice_create_tm"])
        f["if_adjusted"] = f["if_adjusted"].astype("int8")
        f.to_parquet(fn, index=False, compression="zstd")
        log(f"financials_pit: {f.shape}, {fn.stat().st_size/1e6:.1f} MB")
    else:
        log("financials_pit exists, skip")

    # ---- 2) daily extras ----
    fn2 = OUT / "daily_extras.parquet"
    if not fn2.exists():
        parts = []
        for i, ch in enumerate(chunks(ids, CHUNK)):
            r = rqdatac.get_price(ch, start_date=START, end_date=END, frequency="1d",
                                  fields=["prev_close", "limit_up", "limit_down", "num_trades"])
            if r is not None and len(r):
                parts.append(r.reset_index())
            if i % 3 == 0:
                log(f"  price chunk {i}")
        p = pd.concat(parts, ignore_index=True)
        p["order_book_id"] = p["order_book_id"].astype("category")
        p["date"] = pd.to_datetime(p["date"])
        for c in ["prev_close", "limit_up", "limit_down", "num_trades"]:
            p[c] = pd.to_numeric(p[c], errors="coerce").astype("float32")
        p.to_parquet(fn2, index=False, compression="zstd")
        log(f"daily_extras: {p.shape}, {fn2.stat().st_size/1e6:.1f} MB")
    else:
        log("daily_extras exists, skip")

    # ---- 3) open auction ----
    fn3 = OUT / "open_auction.parquet"
    if not fn3.exists():
        parts = []
        for i, ch in enumerate(chunks(ids, CHUNK)):
            r = rqdatac.get_open_auction_info(ch, start_date=START, end_date=END,
                                              fields=["open", "volume", "total_turnover"])
            if r is not None and len(r):
                parts.append(r.reset_index())
            if i % 3 == 0:
                log(f"  auction chunk {i}")
        a = pd.concat(parts, ignore_index=True)
        a = a.rename(columns={"open": "auction_open", "volume": "auction_volume",
                              "total_turnover": "auction_turnover"})
        a["order_book_id"] = a["order_book_id"].astype("category")
        a["datetime"] = pd.to_datetime(a["datetime"]).dt.normalize()
        a = a.rename(columns={"datetime": "date"})
        for c in ["auction_open", "auction_volume", "auction_turnover"]:
            a[c] = pd.to_numeric(a[c], errors="coerce").astype("float32")
        a.to_parquet(fn3, index=False, compression="zstd")
        log(f"open_auction: {a.shape}, {fn3.stat().st_size/1e6:.1f} MB")
    else:
        log("open_auction exists, skip")

    # 体积汇总
    for f in sorted(OUT.glob("*.parquet")):
        log(f"  {f.name}: {f.stat().st_size/1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
