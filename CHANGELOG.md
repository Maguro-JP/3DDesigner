# CHANGELOG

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
