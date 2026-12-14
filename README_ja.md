# JPYC オンチェーン・パネルデータ基盤

新JPYC(電子決済手段、`0xE7C3D8C9a439feDe00D2600032D5dB0Be71C3c29`、Ethereum / Polygon / Avalanche / Kaia 共通)の**全Transferイベント**をパブリックRPCから取得し、卒業研究(拡散プロセスの実証分析)に直接使える日次パネルデータセットを構築するツール一式。APIキー・課金は一切不要。

> 注意: 前払式JPYC(JPYC Prepaid、旧v1)は**別コントラクト**。この基盤は電子決済手段版のみを対象とする。両者を比較したい場合は config.py にコントラクトを追加すれば同じ仕組みで収集できる。

---

## 1. ファイル構成

| ファイル | 役割 |
|---|---|
| `config.py` | チェーン設定・RPCエンドポイント・閾値・バケット定義。**研究上のパラメータは全部ここ** |
| `rpc.py` | JSON-RPCクライアント(エンドポイント自動切替・リトライ) |
| `collector.py` | 全Transferログの取得(チェックポイント付き、中断・再開可) |
| `panel_builder.py` | 生イベント → 日次パネル・アドレス台帳・コホート保持・スナップショット |
| `analyze.py` | 標準図表8枚をPNG出力 |
| `known_addresses.csv` | 運営・CEX等の手動ラベル(除外リスト) |
| `dune_queries.sql` | Duneでの検証用クエリ3本 |
| `JPYC_panel_colab.ipynb` | Colab実行用ノートブック |
| `make_synthetic.py` | 合成データ生成(動作確認用。実運用では不要) |

## 2. 使い方(最短ルート)

```bash
pip install pyarrow            # Colabはこれだけ。pandas等は既存
python collector.py avalanche  # 軽いチェーンで動作確認
python collector.py            # 全4チェーン(Polygonが一番重い)
python panel_builder.py        # パネル構築(チェーン別 + combined)
python analyze.py combined     # 図表生成
```

- **中断・再開**: `collector.py` は `data/checkpoint_{chain}.json` に進捗を保存する。Colabが切れても同じコマンドで続きから走る。Googleドライブをマウントして作業ディレクトリをドライブ上に置くこと(ノートブック参照)。
- **更新**: 後日もう一度 `collector.py` を実行すれば前回の続き(新しいブロック)だけ取得する。日次パネルを最新化するには builder → analyze を再実行。
- **やり直し**: `data/checkpoint_*.json` と `data/shards_*` を消せば最初から。
- **完全性チェック**: builder 実行時に「⚠ 負残高アドレス」警告が出たら**取得漏れ**(ERC-20で残高は負にならないため)。そのチェーンの checkpoint を消して収集し直す。
- **総量検証**: 最新日の `circulating_supply` を JPYC Info や explorer の totalSupply、`dune_queries.sql` の結果と突き合わせる。誤差ゼロで一致するのが正常(丸め以外)。

## 3. 出力ファイルの読み方

scope は `ethereum / polygon / avalanche / kaia / combined`。**combined はアドレス単位でチェーン横断合算したもの**——EVM系では同一アドレス=同一の鍵保有者である蓋然性が高いので、これが「ユニーク保有者数」の最良の近似になる。チェーン別の単純合計は同一人物を重複カウントするので、公表値(例: JPYC Infoのホルダー数)と比較する際はどちらの定義かを必ず確認すること。**論文の112,090→60,587という数字がどちらの定義だったかも、この基盤で再現して確かめられる。**

### 3.1 `daily_panel_{scope}.csv` — 本体

| 列 | 定義 | 研究上の意味・読み方 |
|---|---|---|
| `transfers` | その日のTransfer件数 | 活動量の最も生な指標。**イベントスタディの従属変数候補** |
| `mint_count / mint_volume` | 0x0からの発行(=JPYC EXでの発行) | **一次需要**。新規資金流入 |
| `burn_count / burn_volume` | 0x0への償還 | 出口。mintとの差の累積が流通量 |
| `p2p_volume` | 発行・償還以外の送金額 | **実際に「使われている」度合い**。mint/burnに対するp2pの比率が上がる=保有から利用への移行 |
| `unique_senders / receivers / active_addresses` | その日に送金/受取/どちらかをしたアドレス数 | DAU相当。holdersと違い「動いている」人数 |
| `new_addresses` | 初めて残高>0になったアドレス数 | **Bassモデルの採用者系列はこれの累積**。イベントスタディの従属変数の第一候補 |
| `zeroed_addresses` | 残高が>0→0になった数 | 離脱。new−zeroedが純増 |
| `resurrected_addresses` | 一度ゼロ化→再び>0 | 再利用。これが多い=決済利用(使い切って補充)の兆候でもある |
| `holders_gt0` | 残高>0のアドレス数 | 公表される「ホルダー数」に相当 |
| `holders_ge1/100/1000/10000` | 残高が各閾値(円)以上の数 | **ダスト感度分析**。下記4.1参照 |
| `circulating_supply` | 総流通量(除外アドレス除く残高合計) | JPYC Infoの流通量と照合 |
| `n_{bucket} / val_{bucket}` | 保有帯別のアドレス数/金額 | 帯: <1千 / 1千〜1万 / 1万〜10万 / 10万〜100万 / 100万円〜 |
| `share_holders_lt10k` | 1万円未満保有者の割合 | **論文の「82–98%」主張の直接検証**。時系列で見られるのがポイント |
| `gini / top10_share / top100_share` | 集中度 | 分散化の進行度。低下トレンド=一般層への広がりと整合 |
| `mean / median_balance` | 平均・中央値残高 | 平均≫中央値の乖離=分布の歪み |
| `active_addresses_ex_hub`等(`_ex_hub`サフィックス) | 上記の保有者・アクティブアドレス系列(active_addresses/holders_gt0/circulating_supply/new_addresses等)を、`dex_hub_addresses.csv`記載のDEXルーター/プールも除外して再計算したもの | 無印の列は運営ウォレットのみ除外(DEXハブ含む「広い普及」)、`_ex_hub`は運営+DEXハブ除外(「直接的なP2P利用」)。両方参照することで、DEX経由も含めた普及とネイティブなP2P利用を切り分けられる。`transfers`等イベント自体は削除していないので両者で一致 |

### 3.2 `address_master_{scope}.csv` — アドレス台帳

1行=1アドレス。`first_seen`(獲得日) / `last_active` / 累計入出金 / 取引回数 / ユニーク相手方数 / mint受領・burn実行フラグ。

- **これが生存分析(Kaplan-Meier / Cox)の入力**。`first_seen`が観察開始、`balance==0`かつ`last_active`が離脱イベント、`balance>0`が打ち切り。
- **共変量が既に入っている**: 獲得時期(キャンペーン期ダミー)、mint受領(自分で発行した=能動的ユーザー)vs 受取のみ(エアドロップ/送金受領)、取引回数、相手方数。
- 将来のXデータ連携: ウォレットアドレスを公開しているXアカウントとの突合キーにもなる。

### 3.3 `cohort_retention_{scope}.csv` + ヒートマップ(図08)

獲得週コホート×経過週の保有継続率(残高≥`RETENTION_THRESHOLD`)。**「キャンペーン獲得層は定着しない」仮説の直接検証**。キャンペーン週のコホートだけ保持曲線が急落していれば仮説支持。行(コホート)ごとに横に読む: 右に行くほど暗くなる速度が離脱速度。

### 3.4 `flag_candidates_{scope}.csv` — 要ラベリング

ユニーク相手方数(degree)と取扱量の上位40アドレス。CEXホットウォレット・運営・決済コントラクトはここに浮上する。**explorerで確認して `known_addresses.csv` に `category=exclude` で追記 → builder再実行**、が運用ループ。除外前後の両方の数字を持っておくと、頑健性チェック(robustness)として論文に書ける。

なお、取引量が極端に多いDEXルーター/プール等(実ユーザーではない中継アドレス)は`known_addresses.csv`とは別枠の`dex_hub_addresses.csv`で管理する。こちらは発行/償還/internal分類には使わず、`daily_panel_{scope}.csv`の`_ex_hub`列(上記3.1参照)にのみ反映される。基準は取引量1000件以上(2026-08-09時点でpolygon 78件)。

### 3.5 `balances_latest_{scope}.csv`

最新の残高スナップショット(降順)。上位保有者の確認、保有分布の任意の再集計に。

## 4. 研究への接続(どの分析に何を使うか)

### 4.1 「112k→60k問題」の分解(最優先でやる価値がある)
図01(閾値バンド)を見る。**`holders_gt0`が急落しているのに`holders_ge1000`がほぼ平坦なら、減少の正体は「ダストの掃き出し」であって実ユーザーの離脱ではない**。逆に全バンドが同時に落ちていれば本当の離脱。さらに図02の`zeroed_addresses`のスパイク日と、ニュースパイプラインのイベント(キャンペーン終了日など)を突き合わせれば、機序まで特定できる。これだけで論文の5.2節の「仮説」を検証結果に格上げできる。

### 4.2 Bassモデル
`new_addresses`の累積(=累積採用者数。純減しない系列)に対してp(革新係数)・q(模倣係数)を推定。`scipy.optimize.curve_fit`で3パラメータ(m, p, q)を当てるだけ。チェーン別に推定して比較するのも面白い(Kaia=LINE系ユーザーは模倣係数が高い、等の仮説)。

### 4.3 イベントスタディ/中断時系列
従属変数: `new_addresses`(獲得)、`mint_volume`(資金流入)、`p2p_volume`(利用)。説明変数: ニュースDBのタグ付きイベント日ダミー。カウントデータなのでPoisson/負の二項回帰、曜日固定効果とトレンドを入れる。**「どの種類のイベントが獲得を生み、どれが利用を生むか」**が答えられる。

### 4.4 生存分析
3.2の通り。コホート(獲得週)を層別にしたKaplan-Meier曲線を並べるのが第一歩。

### 4.5 規制起因仮説のベースライン比較
「1万円未満82–98%は規制の帰結」と主張するには、**同じ手法を他トークン(例: Avalanche上のUSDC)に適用して分布を比較**する必要がある。config.pyのコントラクトアドレスを差し替えるだけで同じパイプラインが走る。他トークンでも小口が8–9割なら、規制ではなくトークン一般の性質。

## 5. 既知の限界(論文のlimitationsにそのまま書ける)

1. **アドレス≠人**。1人が複数アドレス、CEX内の多数ユーザーが1アドレス。除外リストと閾値感度で緩和はできるが解消はしない。
2. **combinedの前提**: 同一アドレス=同一主体はEVM系では強い仮定ではないが、スマートコントラクトウォレット等の例外はある。
3. **タイムスタンプはグリッド補間**(誤差±数分程度)。日次集計には影響しないが、時間単位の分析をするなら `ts_grid_step` を小さくする。
4. **CEX内部の移転は見えない**(オフチェーン)。取引所経由の保有・売買はmint/burn/入出金しか観測できない。
5. パブリックRPCはレート制限がある。Polygonの初回フルスキャンは数時間かかり得る。失敗しても再開できるので放置でよい。
6. **Polygonの一部アドレスで残高が負になる既知の欠落が残っている(2026-08-09時点でpolygon 36件、combined 31件)**。原因はEtherscan API経由でのログ収集における取得漏れ(詳細はcollector.pyの`ETHERSCAN_MAX_PAGES`周辺のコメント参照。2026-08-09に2→1へ変更し新規発生は抑制済み)。過去分については、取引量1000件以上のDEXルーター/プール等(`dex_hub_addresses.csv`、78件)を巻き込むと復旧作業自体が新たな負残高を誘発する「モグラ叩き」現象を確認したため、低取引量アドレス(<100件、145件)のみを対象に非再帰の補完を実施し163件→36件まで改善した。残る36件(高頻度アドレスに接続するものが中心)は追加の復旧を保留し、既知の限界として記録する。`address_master_{scope}.csv`の`balance`が負のアドレスがこれに該当する。
   - **2026-12-12 追記(原因の確かめ)**:2026-08-15 の補完(275ced3、13,306件。8/09 の 373eacb の350件を含む)は `data/events_polygon.parquet` に直接書かれていたが、`collector.py` は毎回 `data/shards_polygon/*.parquet` だけから events を作り直すため、**2026-09-01 の月次更新で補完した行がすべて消えた**(block 90,151,319〜91,387,084、UTC 2026-07-13〜08-03)。9月以降の負残高はこれで説明でき、消えた行を戻すと負残高のアドレスは0になる(2026-12-12 時点のデータで確かめた)。9月以降の新しい取りこぼしは、公開 RPC(キー不要、50ブロックずつ)で月次更新の境目と無作為の区間を照らし合わせて確かめた(結果は 04_x-text/docs/decisions.md 2026-12-12 #4)。補う手順は `repair_missing.py`(補った行を shards に `repair_*.parquet` として書くので、次の作り直しでも消えない)。

## 6. カスタマイズ

- 閾値・バケット・保持判定: `config.py` の `DUST_THRESHOLDS / BALANCE_BUCKETS / RETENTION_THRESHOLD`
- RPCが不調: `config.py` の `rpcs` リストに [chainlist.org](https://chainlist.org) から生きているエンドポイントを足す(先頭が優先)
- 他トークンの比較収集: `JPYC_CONTRACT` を差し替え、`DATA_DIR/OUT_DIR` を変えて実行

## 7. Webサイト・自動更新

- **公開サイト**: [GitHub Pages](https://matsuno04.github.io/jpyc-panel/) で `index.html` を公開している。チェーン切替・スナップショット・時系列グラフ・チェーン間比較・CSVダウンロードを1画面で見られる。
- **イベント注釈**: リポジトリ直下の `events.csv`(列: `date,label,category`)にキャンペーン等の日付を追記すると、主要グラフに縦線+ラベルで自動的に注釈が入る(`category` は `campaign`/`news`/`regulatory` で色分け)。
- **自動更新**: `.github/workflows/monthly.yml` が毎月1日 20:00 UTC に `collector.py` → `repair_missing.py repair` → `repair_missing.py check --strict` → `panel_builder.py` → `analyze.py` を実行し、`data/` `output/` の差分を自動コミットして、GitHub Pages に公開し直す(前は日次の daily.yml)。**2026-12-12 に止める準備をした(下の 9.)。** Pages は、このワークフローを回したときだけ公開し直される(手元からの push では変わらない)。
- **Polygonの高速収集**: Polygonは素の公開RPCだと `eth_getLogs` の範囲制限が厳しく現実的な時間で終わらないため、無料のEtherscan API(v2統合API)経由で取得する仕組みを用意している。リポジトリのSecretsに `ETHERSCAN_API_KEY` を設定すると自動的に使われる(未設定なら通常のRPC走査にフォールバックする)。キーは https://etherscan.io で無料登録すれば取得できる。

## 8. 将来の自分へ(数か月後に再開するときのガイド)

**2026-12-12 から、毎月の自動の更新は止める(下の 9.)。** 再開するときは 9. の手順に従う。

- **公開サイト**: https://matsuno04.github.io/jpyc-panel/
- **リポジトリ**: https://github.com/matsuno04/jpyc-panel

### サイトの修正・機能追加を頼むとき

AIアシスタント(Claude Code)に、リポジトリのパスを開いた状態で頼めば十分動く。特別な準備は不要。例えば:

> 「jpyc-panelのサイトで、◯◯のグラフに△△を追加してほしい」
> 「index.htmlのスナップショット欄に□□の指標を足して」

### 新しい運営/取引所アドレスを除外してほしいとき

以下のどちらかで依頼すれば良い。

1. **調査から丸投げする場合**(推奨): 「`output/flag_candidates_{チェーン名}.csv` を確認して、新しい運営っぽいアドレスがないか調べて、あれば `known_addresses.csv` に追記してパネルを再構築・pushして」とだけ言えば、AIが自動でブロックエクスプローラーを調べて判断してくれる。
2. **自分で見つけたアドレスがある場合**: アドレス・チェーン名に加えて、ブロックエクスプローラー(Kaia→KaiaScan、Ethereum→Etherscan、Polygon→Polygonscan、Avalanche→Snowtrace)で見えるラベルやタグのスクリーンショット・説明を渡すと確実。「Public Name Tag」が付いていれば一番確実な根拠になる。

### 除外・ラベリングの現在の考え方(判断基準)

- **exclude**: 運営(発行体)のウォレットや、公式ラベルの付いた償還コントラクト等、明確に「一般ユーザーではない」と確認できたもの
- **watch**: 大口だが正体不明、または非カストディアルウォレットサービス(Unifi等)関連で「実ユーザー資産の可能性がある」もの → 除外せず保留
- 判断に迷う場合は焦って除外せず、`watch` にして保留するのが安全(除外しすぎると流通量を過小評価してしまう)

## 取りこぼしの自動の補完(2026-12-12 に monthly.yml に入れた)

`.github/workflows/monthly.yml` の「Collect transfer events」のあと・「Build monthly panel」の前に、次の2段を入れた。`check --strict` は負のアドレスが残ると終了コード1でジョブを止める:

```yaml
      - name: Repair missing transfer events (negative balances)
        env:
          ETHERSCAN_API_KEY: ${{ secrets.ETHERSCAN_API_KEY }}
        run: python repair_missing.py repair polygon ethereum

      - name: Check negative balances (stop if any remain)
        run: python repair_missing.py check polygon ethereum --strict
```

- 残高が一度でも負になるアドレスだけを対象に、その送受信を Etherscan API V2(chainid)から取り直し、無い行を `data/shards_<chain>/repair_<日時>_etherscan_r<回>.parquet` に書いて events を作り直す。最大3回くり返す。記録は `data/repair_log_<chain>.json`。
- 手元では `.env` に `ETHERSCAN_API_KEY=...` を書けば読む(`.env` は `.gitignore` 済み)。キー無しで回せるのは `check` と `restore-git`(過去のコミットの events から戻す)。

## 9. 論文で使う版の固定と、毎月の更新の停止(2026-12-12)

論文の分析期間は 2026-10-31(JST)まで。それより後のデータは使わないので、毎月の自動の更新を止め、今の版を「論文で使う版」として固定した。

### 9.1 論文で使う版
- **git のタグ `thesis-data-v1`**:2026-12-02 の月次更新のデータに、Polygon の消えた補完の行(275ced3・373eacb の 13,306 行)を `repair_missing.py restore-git` で戻したもの。`data/events_*.parquet` は zstd で書き直し済み(中身は同じ)。残高が一度でも負になるアドレスは4チェーンとも無い。
- **OneDrive のコピー**:`jpyc_backup/01_onchain/thesis-data-v1/`(タグの `git archive` の zip と、中のファイルの SHA256 の一覧)。
- **取引記録の外から作ったラベルの一覧**(タグに入っている。止めた時点の版):
  - `known_addresses.csv`:運営・取引所などの手動のラベル(`exclude` は集計から除く、`watch` は保留)
  - `dex_hub_addresses.csv`:DEX のルーター・プール等の中継アドレス(polygon の Transfer の件数が1000件以上。373eacb で作った一覧)
  - `events.csv`:図の縦線の出来事の一覧(手で足したもの)
  - `config.py`:コントラクトのアドレス・チェーンごとの deploy_block・閾値
  - 04_x-text 側のラベル(発行体の投稿者など)は 04 のリポジトリで管理している。

### 9.2 取り終えた最後のブロック(`data/meta_<chain>.json` の `last_scanned`。日時はそのブロックの時刻)

| チェーン | 最後のブロック | 日時(UTC) | 日時(JST) |
|---|---|---|---|
| ethereum | 26,543,440 | 2026-12-02 15:49:59 | 2026-12-03 00:49 |
| polygon | 98,347,874 | 2026-12-02 16:01:35 | 2026-12-03 01:01 |
| avalanche | 102,004,424 | 2026-12-02 16:11:05 | 2026-12-03 01:11 |
| kaia | 234,023,158 | 2026-12-02 16:17:01 | 2026-12-03 01:17 |

続きは `data/checkpoint_<chain>.json` の `next_block`(= 上の番号 + 1)から取る。

### 9.3 止め方(GitHub の上でワークフローを無効にする。ファイルは消さない)
- **2026-12-14 に無効にした**(`disabled_manually`)。止める前に、9月以降の取りこぼしが無いことを無料の公開 RPC で照らし合わせた(月次の境目3つ・無作為の区間20〔うち1つは取引なし〕で欠けなし。消えていた範囲の2区間で、戻した行を RPC でも見つけられることを確かめた)。
- `gh workflow disable monthly.yml --repo matsuno04/jpyc-panel`(または Actions タブ → monthly → 「Disable workflow」)。
- GitHub Pages(https://matsuno04.github.io/jpyc-panel/)は、2026-12-12 に `.github/workflows/pages_thesis.yml` でタグ `thesis-data-v1` の版を公開し直した(データは取らない。図だけタグの output/ の CSV から analyze.py で描き直す。ページの説明の文を「論文で使う版(thesis-data-v1、commit …)」に替え、`pages_version.json` を置く。リポジトリには commit しない)。monthly.yml を止めたあとも、この版のまま残る。
- 公開し直すとき:`gh workflow run pages_thesis.yml --repo matsuno04/jpyc-panel -f ref=thesis-data-v1`。monthly.yml を再開すると、次の月次の回で Pages は新しいデータの版に置き換わる。

### 9.4 再開の手順
1. ワークフローを有効に戻す:`gh workflow enable monthly.yml --repo matsuno04/jpyc-panel`。手で1回回すときは `gh workflow run monthly.yml`。
2. **要るキー**:Etherscan API V2 のキー(GitHub の Secrets の `ETHERSCAN_API_KEY`。手元では環境変数か `.env` の `ETHERSCAN_API_KEY=`。`.env` は git に入れない)。ethereum・polygon は Etherscan(chainid 1・137)から取る。キーが無いと素の RPC に切り替わるが、polygon は現実的な時間で終わらない。avalanche・kaia は公開 RPC(キー不要)。
3. 手元で回すときの順:
   1. `python collector.py`(4チェーン。`checkpoint` の `next_block` から続きを取り、`data/shards_<chain>/` に足して、`events_<chain>.parquet` を shards から作り直す)
   2. `python repair_missing.py repair polygon ethereum`(負の残高があれば Etherscan から補う。無ければ何もしない)
   3. `python repair_missing.py check --strict`(負が残れば止まる。黙って進めない)
   4. `python panel_builder.py` → `python analyze.py <scope>`(ethereum / polygon / avalanche / kaia / combined)
4. **続きから足すときの注意**:
   - `events_<chain>.parquet` には直接書き足さない。毎回 shards だけから作り直すので、直接書いた行は次で消える(2026-09 に起きた)。補うときは shards に別のファイルとして置く(`repair_missing.py` はそうしている)。
   - `make_synthetic.py` は回さない(本物の events と meta を合成データで上書きする。2026-12-12 に import だけで上書きされたので、直接回したときだけ動くようにした)。
   - `repair_polygon.py`(古い)は events に直接書き、ページの続きを使うので使わない。
   - 止めていた間(2026-12-02 以降)の取引は、再開した最初の回でまとめて取る。1回で取る量が多いので、Etherscan の無料枠の回数の上限に気をつける(失敗すれば止まり、checkpoint から続きを取れる)。
   - 再開すると `data/` `output/` が書き換わる。論文の数字はタグ `thesis-data-v1` の版で出すこと(04_x-text は 01_onchain の作業コピーを読むので、論文の数字を出し直すときは `git checkout thesis-data-v1` してから)。
   - `known_addresses.csv`・`dex_hub_addresses.csv` に足すと、過去の日の集計も変わる。論文の版と比べるときは、足す前と後を分けて記録する。
