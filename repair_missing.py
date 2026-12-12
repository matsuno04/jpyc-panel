# -*- coding: utf-8 -*-
"""Transfer イベントの取りこぼしを見つけて補う(2026-12-12 に作った。毎月の収集のあとに回す想定)。

  python repair_missing.py check   [chain ...] [--strict]    # キー不要。残高が一度でも負になるアドレスがあるか(--strict はあれば終了コード1)
  python repair_missing.py restore-git <commit,...> [chain]  # キー不要。過去のコミットの events にあって今の shards に無い行を戻す(--dry-run あり)
  python repair_missing.py repair  [chain ...]               # キーが要る。負になるアドレスの送受信を Etherscan から取り直して足す(--dry-run あり)

なぜ要るか(docs は README_ja.md「既知の限界」6):
  2026-08 の補完(373eacb・275ced3)は data/events_<chain>.parquet に直接書いた。ところが collector.py は毎回
  data/shards_<chain>/*.parquet だけから events を作り直すので、2026-09-01 の更新で補完した行(計 13,306件)が消え、
  負残高が戻った。**このスクリプトは補った行を shards_<chain>/repair_<日付>_<種類>.parquet に書く**ので、
  次の作り直しでも残る(collector.py は shards の *.parquet をすべて読む)。
repair のやり方:
  - 対象:イベントを時刻の順に足し引きして、残高が一度でも負になるアドレス(取りこぼした受け取りがあると負になる)。
  - そのアドレスを送り手(topic1)・受け手(topic2)に置いた getLogs を、deploy_block〜last_scanned で取る。
    ページの続き(page=2 以降)は使わない(続きで欠けることが分かっている。collector.py の ETHERSCAN_MAX_PAGES)。
    1000件ちょうど返ったら範囲を半分にして取り直す。
  - 今の events に無い行(tx_hash・log_index・from・to・value_raw で比べる)を足し、events を作り直して、もう一度数える。
    足した行の相手が新しく負になることがあるので、MAX_ROUNDS 回までくり返す(前の「モグラ叩き」への手当て)。
  - 記録:data/repair_log_<chain>.json に、いつ・何回目・対象の数・足した行の数・足した行のブロックの範囲を足していく。
キー:環境変数 ETHERSCAN_API_KEY。無ければ同じフォルダの .env の ETHERSCAN_API_KEY=... を読む(.env は .gitignore 済み)。
  キーの値は画面にもログにも出さない。Etherscan API V2(https://api.etherscan.io/v2/api、chainid)だけを使う。
毎月の自動の収集(monthly.yml)では、collector.py のあとに repair → check --strict を回す(2026-12-12、Manato 決定)。
"""
import argparse
import glob
import io
import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import pandas as pd

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from config import CHAINS, DATA_DIR, EVENTS_PARQUET_KW, JPYC_CONTRACT, TRANSFER_TOPIC
from collector import decode_log_etherscan

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = "https://api.etherscan.io/v2/api"
PAGE = 1000
MAX_ROUNDS = 3
MAX_ADDR_PER_ROUND = 3000
KEY_COLS = ["tx_hash", "log_index", "from", "to", "value_raw"]
ZERO = "0x0000000000000000000000000000000000000000"


def api_key():
    k = os.environ.get("ETHERSCAN_API_KEY", "").strip()
    if k:
        return k
    p = os.path.join(HERE, ".env")
    if os.path.exists(p):
        for line in open(p, encoding="utf-8"):
            if line.strip().startswith("ETHERSCAN_API_KEY="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def keys(df):
    return set(map(tuple, df[KEY_COLS].astype(str).values))


def shards(chain):
    return sorted(glob.glob(os.path.join(DATA_DIR, f"shards_{chain}", "*.parquet")))


def rebuild(chain, write=True):
    """collector.py の最後と同じ作り方(shards をすべて読み、重複を除き、並べる)。"""
    ev = pd.concat([pd.read_parquet(s) for s in shards(chain)], ignore_index=True)
    ev = ev.drop_duplicates(subset=KEY_COLS).sort_values(["block", "log_index"]).reset_index(drop=True)
    if write:
        ev.to_parquet(os.path.join(DATA_DIR, f"events_{chain}.parquet"), **EVENTS_PARQUET_KW)
        mp = os.path.join(DATA_DIR, f"meta_{chain}.json")
        meta = json.load(open(mp))
        meta["n_events"] = int(len(ev))
        json.dump(meta, open(mp, "w"), indent=2)
    return ev


def ever_negative(ev):
    ev = ev.sort_values(["block", "log_index"])
    bal, neg = {}, set()
    for f, t, v in zip(ev["from"].str.lower(), ev["to"].str.lower(), ev["value_raw"]):
        v = int(v)
        if f != ZERO:
            bal[f] = bal.get(f, 0) - v
            if bal[f] < 0:
                neg.add(f)
        if t != ZERO:
            bal[t] = bal.get(t, 0) + v
    return neg


def write_shard(chain, rows, kind):
    name = f"repair_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{kind}.parquet"
    path = os.path.join(DATA_DIR, f"shards_{chain}", name)
    rows.to_parquet(path, index=False)
    return path


def log_run(chain, entry):
    p = os.path.join(DATA_DIR, f"repair_log_{chain}.json")
    log = json.load(open(p, encoding="utf-8")) if os.path.exists(p) else []
    log.append(entry)
    json.dump(log, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


# ---------------------------------------------------------------------------- check
def cmd_check(chains, strict=False):
    bad = []
    for c in chains:
        n = len(ever_negative(pd.read_parquet(os.path.join(DATA_DIR, f"events_{c}.parquet"))))
        print(f"[{c}] 残高が一度でも負になるアドレス: {'なし' if n == 0 else 'あり(取りこぼしの疑い。repair で補う)'}")
        if n:
            bad.append(c)
    if strict and bad:
        sys.exit(f"[ERROR] 負になるアドレスが残っている: {bad}。黙って進めずに止める(--strict)")


# ---------------------------------------------------------------------------- restore-git
def cmd_restore_git(commits, chain, dry):
    have = keys(rebuild(chain, write=False))
    got = []
    for cm in commits:
        raw = subprocess.run(["git", "show", f"{cm}:data/events_{chain}.parquet"], cwd=HERE, capture_output=True, check=True).stdout
        old = pd.read_parquet(io.BytesIO(raw))
        miss = old[[k not in have for k in map(tuple, old[KEY_COLS].astype(str).values)]]
        got.append(miss)
        print(f"[{chain}] {cm}: 今の shards に無い行 {len(miss):,}")
    add = pd.concat(got).drop_duplicates(subset=KEY_COLS)
    if add.empty:
        print("戻す行なし")
        return
    cur = rebuild(chain, write=False)
    after = ever_negative(pd.concat([cur, add[cur.columns]]))
    print(f"[{chain}] 戻す行 {len(add):,}(block {add.block.min():,}〜{add.block.max():,})。戻したあと負になるアドレス: "
          f"{'なし' if not after else 'あり'}")
    if dry:
        print("--dry-run なので書かない")
        return
    path = write_shard(chain, add[cur.columns], "git")
    rebuild(chain)
    log_run(chain, {"at": datetime.now(timezone.utc).isoformat(), "mode": "restore-git", "commits": commits,
                    "n_added": int(len(add)), "block_min": int(add.block.min()), "block_max": int(add.block.max()),
                    "shard": os.path.basename(path), "negative_after": len(after)})
    print(f"書いた: {path}。panel_builder.py を回し直すこと")


# ---------------------------------------------------------------------------- repair
def get_logs(chain_id, key, frm, to, pos, addr):
    topic = "0x" + "0" * 24 + addr[2:]
    p = {"chainid": chain_id, "module": "logs", "action": "getLogs", "address": JPYC_CONTRACT, "topic0": TRANSFER_TOPIC,
         f"topic0_{pos}_opr": "and", f"topic{pos}": topic, "fromBlock": frm, "toBlock": to, "page": 1, "offset": PAGE,
         "apikey": key}
    req = urllib.request.Request(BASE + "?" + urllib.parse.urlencode(p), headers={"User-Agent": "jpyc-panel/1.0"})
    for attempt in range(6):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                d = json.loads(r.read().decode())
            if d.get("status") == "0":
                msg = str(d.get("message", ""))
                if "No records found" in msg:
                    return []
                raise RuntimeError(msg)
            return d.get("result") or []
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(min(2 * (attempt + 1), 15))
    raise RuntimeError(f"Etherscan が6回続けて失敗: {type(last).__name__}")  # キーを含む URL は出さない


def fetch_addr(chain_id, key, lo, hi, pos, addr):
    out, stack = [], [(lo, hi)]
    while stack:
        a, b = stack.pop()
        r = get_logs(chain_id, key, a, b, pos, addr)
        time.sleep(0.22)  # 無料枠(秒5回)
        if len(r) >= PAGE and b > a:
            m = (a + b) // 2
            stack += [(m + 1, b), (a, m)]
        else:
            if len(r) >= PAGE:
                print(f"  [WARN] 1ブロックで {PAGE} 件以上(block {a})。そのまま受け入れる")
            out += r
    return out


def cmd_repair(chains, dry):
    key = api_key()
    if not key:
        sys.exit("ETHERSCAN_API_KEY が無い(環境変数か 01_onchain/.env)。check と restore-git はキー無しで回せる")
    for c in chains:
        cfg = CHAINS[c]
        if not cfg.get("etherscan_chain_id"):
            print(f"[{c}] Etherscan で取っていないチェーンなので飛ばす")
            continue
        meta = json.load(open(os.path.join(DATA_DIR, f"meta_{c}.json")))
        lo, hi = int(meta["deploy_block"]), int(meta["last_scanned"])
        ev = rebuild(c, write=False)
        done = set()
        for rnd in range(1, MAX_ROUNDS + 1):
            neg = sorted(ever_negative(ev) - done)[:MAX_ADDR_PER_ROUND]
            if not neg:
                print(f"[{c}] {rnd}回目:負になるアドレスなし。終わり")
                break
            have = keys(ev)
            rows = []
            for i, addr in enumerate(neg, 1):
                for pos in (1, 2):
                    for lg in fetch_addr(cfg["etherscan_chain_id"], key, lo, hi, pos, addr):
                        r = decode_log_etherscan(lg)
                        k = tuple(str(r[x]) for x in KEY_COLS)
                        if k not in have:
                            have.add(k)
                            rows.append(r)
                print(f"  [{c}] {rnd}回目 {i}/{len(neg)}  足す行 {len(rows):,}", end="\r")
            done |= set(neg)
            add = pd.DataFrame(rows)
            print(f"\n[{c}] {rnd}回目:対象 {len(neg):,} アドレス、足す行 {len(add):,}")
            entry = {"at": datetime.now(timezone.utc).isoformat(), "mode": "repair", "round": rnd, "n_addresses": len(neg),
                     "n_added": int(len(add)), "dry_run": dry}
            if not add.empty:
                entry.update(block_min=int(add.block.min()), block_max=int(add.block.max()))
                ev = pd.concat([ev, add[ev.columns]]).drop_duplicates(subset=KEY_COLS)
                if not dry:
                    entry["shard"] = os.path.basename(write_shard(c, add[ev.columns], f"etherscan_r{rnd}"))
            entry["negative_after"] = len(ever_negative(ev))
            if not dry:
                log_run(c, entry)
            if add.empty:
                break
        if not dry:
            rebuild(c)
        left = ever_negative(ev)
        print(f"[{c}] 終わり。負になるアドレス: {'なし' if not left else 'まだある(README の既知の限界に記録する)'}"
              + ("(--dry-run なので書いていない)" if dry else "。panel_builder.py を回し直すこと"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["check", "restore-git", "repair"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--strict", action="store_true")
    a = ap.parse_args()
    if a.mode == "check":
        cmd_check(a.args or [c for c in CHAINS if CHAINS[c].get("etherscan_chain_id")], a.strict)
    elif a.mode == "restore-git":
        if not a.args:
            sys.exit("コミットを指定する(例:275ced3,373eacb)")
        cmd_restore_git(a.args[0].split(","), a.args[1] if len(a.args) > 1 else "polygon", a.dry_run)
    else:
        cmd_repair(a.args or [c for c in CHAINS if CHAINS[c].get("etherscan_chain_id")], a.dry_run)


if __name__ == "__main__":
    main()
