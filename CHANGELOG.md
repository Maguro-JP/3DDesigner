# CHANGELOG

## 1.0.1（2026-12-24）

- AtelIer の中にあった「絵を立体にする」窓を、この拡張の部品（`atelier_extension/designer3d/atelier_parts/`）へ移した。AtelIer 0.1.512 から、この拡張を入れると今までと同じに開く。
- README の「AtelIer に同梱」の説明を、今の入れ方に直した。

## 1.0.0（2026-12-06）

版の仕組みを新設した最初の正式版。VERSION・pyproject.toml・package.json・この CHANGELOG の見出し・Release の版番号を 1.0.0 で一致させる。内容は継続バグ探索（Issue #7、2026-12-06 06:20 / 07:20）の指摘への修正。

- figure_human: MACRO_RANGES に caucasian / african / asian を追加し、DEFAULTS と一致させた。3値の合計が1を超える指定は 400 で拒否する。BLENDER_BIN が無効な場合は探索を打ち切らず次の候補へ進む。Blender の HUMAN_OK 行が壊れている場合は HumanFigureError で返す。timeout が正でない場合は拒否する。mpfb_data_present は Blender の版を固定せず、どの版の設定ディレクトリでも資産を探す。
- blender_human_build: Blender 外でも import できるようにし、スクリプト自身の入力検証（hair の値・数値の範囲と有限性・引数の不足）を追加した。顔ターゲットが1つも無い場合は無言で成功させずエラーにし、一部欠落は FACE_TARGETS_MISSING として出す。肌アセットは固定をやめ、性別・年齢帯・人種ミックスに合う MPFB の肌を選び、名前を生成情報の `skin` で返す（該当アセットが無い場合は従来の young_caucasian_female へフォールバック）。生成物の高さが不正な場合はエラーにする。ヘルパー頂点グループは最初の一致を使う。
- figure_base: segments に小数を渡すと黙って切り捨てていたのを、エラーに変えた（figure_loft と方針を統一）。build_base_body の全身生成の二重実行をやめた。measure_body の鼻先は、測れなかった場合に 0.0 ではなく None を返す。
- figure_loft: string / cells 形式のマスクも、グリッド構築前に幅の上限で拒否する（span 形式と統一）。cells 形式で 1.0 のような float を受理していたのを拒否する。平滑化の重み変数の二重管理と、使われていない covered 配列を削除した。
- mesh_core: 不正な点（数値でない・None・要素不足）は素の例外ではなく GeometryError で返す。耳切りの内部判定を厳密な内部だけにし、対角線上に頂点が乗る輪郭で耳が棄却されないようにした。
- visual_hull: 未知のビューキーを無言で受理していたのを拒否する。未使用の import を削除した。
- shape_format: from_fashion_shape の depth を _num で検証する（None・文字列・非有限・0以下は ShapeError）。境界が閉じ辺を含まないことを docstring と docs に明記した（従来の「輪郭全体」という説明を訂正）。verify_wearing の validate_shape 二重実行をやめ、衣服/人物のペアが無い文書は ok にしない（対象ゼロと貫通なしを区別する）。
- server: 静的配信を画面の HTML だけに制限した（ソース・テスト・設定ファイルは 404）。未知の POST 経路は HTML ではなく JSON の 404 を返す。/api/mesh で unit を検証する（mm 以外は 400）。400 応答の重複ブロックを _send_error_json に統一した。
- 画面: figure.html の GLB 投影をアクセサ0決め打ちから、base.html / human.html と同じプリミティブ走査に変えた。figure.html / four-view.html は X-Silhouette-Scores が無い場合も成功を失敗と表示しない。figure.html の送信パラメータを API 既定（row_step=1、segments=24）に合わせた。base.html から face_width / jaw_ratio を、human.html から人種ミックス・cupsize・firmness を送れるようにした。index.html の「現在の範囲」の説明を実装（縫合関係の表現と着装検証は実装済み、布形状シミュレーションは未実装）に合わせた。
- 拡張（atelier_extension）: OBJ / GLB 保存の書き込み例外を捕捉して理由を表示する。ダイアログ生成（load_core）失敗も警告で出す。preset_points の未知の形は長方形に化けずエラーにする。install.ps1 はステージング経由にし、拡張が使わない visual_hull.py を運ぶのをやめた（test_extension.py の設置試験も同じ形に合わせた）。
- 文書: docs/shape-format.md のサンプル JSON が検証を通るよう back パネルと back.left 境界を足した。README の冒頭と検証節を現状（4経路・実在の試験ファイル）に合わせた。2026-12-01 節の test_figure_loft.py の件数を現物に合わせて訂正した（11件→12件）。
- 試験を追加: test_mesh_core.py / test_visual_hull.py（README が指していたが実在しなかった2件を新設）、test_regressions.py（上記の回帰試験）、test_server_routes.py（静的配信・未知経路・unit）、test_extension.py に拡張の回帰試験3件、test_figure_human.py に肌アセット選択の E2E。


## 2026-12-04（素体生成工程）

- `figure_base.py` を追加：女の子の素体を 3DDesigner 自身の Python（標準ライブラリのみ）で手続き生成する第3の経路。生成に Blender / MPFB は使わない。解剖学のランドマーク（頭身から決まる顎・肩・バスト・ウエスト・ヒップ・股・膝・足首）に断面ステーションを置き、楕円＋角度方向の隆起で造形してロフトする。胸は前面左右2つの隆起、臀部は背面左右2つの隆起。頭部は専用の細かいステーション列で顎・唇・鼻（突出量はパラメータ）・眼窩の窪み・頬から顎への絞りを持つ。腕は肩関節から垂らした管（手は平たいミトン状）。
- パラメータは実寸：身長・頭身・肩幅・バスト/ウエスト/ヒップ/首の周長・顔幅比・顎幅比・鼻の突出量。決め打ち生成ではなく、仕様を変えて作り直せる。生成メッシュの実測寸法（身長・各部の幅・奥行き・鼻先位置）を返し、寸法がパラメータに追随することをテストで固定した。
- サーバーに `POST /api/base-body` を追加：パラメータJSONからGLBを返し、`X-Figure-Info` にパラメータと実測寸法を返す。不正なパラメータは400。
- 画面に「素体からフィギュア」（`base.html`）を追加：スライダーで実寸を指定して生成し、正面・側面の投影プレビューと実測寸法を表示する。トップ画面からリンク。
- 既存2経路との違いと限界を明記：ロフトは楕円断面のみで顔の造形が原理的に不可能、MPFB 経路は生成本体が外部モデルで顔が人形寄り。素体の形状はパラメータからの設計値であり、実在人物の計測・復元ではない。骨盤の底面は平らな蓋、指・耳・髪・衣装は範囲外。
- テストを追加：`test_figure_base.py` 17件（寸法比率・閉多様体・顔の造形・脚の分離・足の向き・腕・パラメータ追随・検証・GLB形式・エンドポイント）。

## 2026-12-03（人体モデルからのフィギュア生成）

- `figure_human.py` と `blender_human_build.py` を追加：Blender ヘッドレス＋MPFB（MakeHuman）で人体モデルそのものからフィギュアを生成する第2の経路。性別・年齢・筋肉・体重・身長・体型・人種・髪型（ロング/ボブ/ショート/なし）を指定でき、目・眉・まつ毛・肌・髪付きのGLBを返す。Blender の探索は `BLENDER_BIN` → `~/workspace/blender/blender-*/` → PATH の順。
- 書き出し前に MakeHuman のヘルパー形状（スカート/髪ヘルパー、関節キューブ）を MPFB 公式の delete-helpers と同じ手順で除去する。ヘルパーは MASK モディファイアで隠れているだけで、glTF 書き出しでは除去されず、そのまま書き出すと脚がスカート状に融合した形状になるため。除去は全アセットの装着・フィットの後に行う（先に除去すると、ヘルパー基準でフィットする髪などが生座標＝約10倍の大きさで書き出される）。
- サーバーに `POST /api/human-figure` を追加：パラメータJSONからGLBを返し、`X-Figure-Info` に生成元（mpfb）・身長・パーツ名を返す。不正なパラメータは400。生成には数十秒かかる。
- 画面に「人体からフィギュア」（`human.html`）を追加：スライダーで体型を決めて生成し、正面投影プレビューと身長を表示する。トップ画面からリンク。
- ロフトとの違いを明記：こちらは画像からの推定・復元ではなく人体モデルからの生成であり、奥行き・背面もモデルの実形状。衣装は付かない（素体のみ）。
- テストを追加：`test_figure_human.py`（パラメータ検証・Blender 不在時のエラー・HTTP 経路・実生成の E2E は Blender/MPFB がある環境でのみ実行）。

## 2026-12-01（単一画像フィギュア生成）

- `figure_loft.py` を追加：正面1枚のシルエットからフィギュアを生成する。各行の塗り区間を楕円断面（奥行き = 幅 × `depth_ratio`、既定0.8）としてロフトし、行間を平滑化してつなぐ。複数区間の行（脚など）は区間ごとの管として合流・分岐させ、蓋で閉じたメッシュにする。マスクは「0/1文字列」「0/1整数」「[開始, 終了] 区間」の3形式を受ける。
- 生成メッシュの正面投影IoUを返す検証を追加：メッシュを正面へ走査線投影し、入力シルエットと比較する。合成人物シルエットでの実測0.9929（平滑化なしでは1.0）。
- サーバーに `POST /api/figure` を追加：マスクJSONからGLB/OBJを返し、`X-Silhouette-Scores` に正面IoUを返す。不正なマスクは400。
- 画面に「1枚の画像からフィギュア」（`figure.html`）を追加：ブラウザーでシルエットを抽出し、奥行き比を指定して生成、正面投影プレビューとIoUを表示する。トップ画面からリンク。
- 正直な限界を明記：奥行きと背面は楕円断面の仮定による推定であり、実物の背面・奥行きの復元ではない。IoUは正面のみを測る。
- テストを追加：`test_figure_loft.py` 12件（閉メッシュ・体積・外形・IoU・複数区間・奥行き比・マスク形式・不正入力・エンドポイント）。

## 2026-12-01

- 共通形状形式 `designer3d.shape.v1` を追加（`shape_format.py`、仕様は `docs/shape-format.md`）。パネル（輪郭＋配置）・境界（輪郭の頂点区間）・縫い合わせ関係（境界同士の対応、長さの不一致は拒否）を、単位mm・mesh_coreと同じ座標系の1つのJSONで表す。
- 変換を追加：FashionDesignerの `fashiondesigner.shape.v2` から衣服パネルへ（`from_fashion_shape`）、計測値から胴・頭・両脚のプリミティブな人物パネルへ（`parametric_body`。人体モデルではない）、複数文書の統合（`merge_documents`）。
- 着装検証 `verify_wearing` を追加：衣服パネルのサンプル点について人物メッシュへの貫通と最小クリアランス、縫い目の隙間を数値で報告する。サンプリング検査であり、布の垂れ・伸び・布厚は対象外。
- サーバーに `POST /api/wearing-report` を追加：共通形式JSONを受け取り、着装検証レポートをJSONで返す（不正な文書は400）。
- テストを追加：`test_shape_format.py`（検証・変換・既知の良好/不良な着装）15件、`test_server_wearing.py`（エンドポイント）2件。

## 2026-11-27

- AtelIer の拡張を追加（`atelier_extension/`）。AtelIer の拡張の置き場に入れると、「3Dデザイン」のメニューから輪郭と厚みを選ぶダイアログが開き、押し出しメッシュの投影プレビューを見ながら OBJ / GLB で保存できる。生成は `mesh_core.py` をそのまま使う。
- `atelier_extension/install.ps1` を追加：拡張一式と `mesh_core.py`、`visual_hull.py` を `C:\ProgramData\AtelIer\extensions\3DDesigner\` へ入れる。
- `test_extension.py` を追加：拡張の形、ダイアログの生成、本体の置き場読み込み（load_dropins）での登録のテスト。
