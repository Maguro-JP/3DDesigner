# 3DDesigner

2D形状データを3Dメッシュに変換する独立ツールです。今できるのは単一輪郭から閉じた三角形メッシュを生成し、OBJ/GLBに書き出すことです。ブラウザー画面からFashionDesignerの形状JSONを直接読み込めます。

## 起動方法

Python 3.10以降があれば、追加パッケージ不要です。

```bash
python server.py
```

`http://127.0.0.1:8766/` を開き、FashionDesignerが出力したJSONを選択し、厚みを入力してOBJまたはGLBを書き出します。

4方向画像を使う場合は、画面の「4方向画像から視覚殻を作成」を開き、正面・背面・左右側面を読み込みます。4方向のシルエット交差からGLBを生成し、生成メッシュの投影と入力シルエットのIoUを各面別に表示します。合成された整合形状で100%になることはテスト済みです。

## API

`POST /api/mesh?format=glb` または `format=obj`

```json
{"points":[[0,0],[100,0],[100,200],[0,200]],"depth":20,"unit":"mm"}
```

レスポンスはOBJ/GLBのファイルです。不正輪郭、面積ゼロ、自己交差、0以下の厚みは拒否します。サーバーはlocalhostのみで待ち受けます。

4面のJSONマスクを `POST /api/visual-hull` に送るとGLBを返し、`X-Silhouette-Scores` に4方向のIoUを返します。初期解像度は幅32×高さ64×奥行32です。マスクを投影し直した結果が元マスクと一致しない場合、100%未満の値をそのまま返します。

## 現在の限界

4方向の処理はシルエット制約から得る視覚殻であり、隠れた形状の真の復元ではありません。単一画像から未撮影の3面を正確に知ることはできません。4方向が同じ正投影・位置・縮尺でない場合は一致率が下がります。材質・色・内部構造・布しわは未実装です。現在の成果を衣服シミュレーションや任意画像の完成3D化とは扱いません。

共通形状形式（下記）でパネル・境界・縫い合わせ関係と着装の干渉検証ができるようになりましたが、検証は押し出しパネルへのサンプリング検査であり、布の垂れ・伸び・実際の布厚はモデル化していません。人物側も計測値からのプリミティブ形状で、人体モデルではありません。

## 共通形状形式と着装検証

`shape_format.py` が共通形式 `designer3d.shape.v1`（単位mm、mesh_core と同じ座標）を定義します。パネル（輪郭＋配置）、境界（輪郭の頂点区間）、縫い合わせ（境界同士の対応）を1つのJSONで表します。詳細は `docs/shape-format.md` です。

- FashionDesignerの形状JSONは `from_fashion_shape` で衣服パネルに変換できます。
- 人物側は `parametric_body` が計測値から胴・頭・両脚のプリミティブパネルを返します（人体モデルではありません）。
- `verify_wearing` が衣服サンプル点の人物メッシュへの貫通と最小クリアランス、縫い目の隙間を数値で報告します。サーバーでは `POST /api/wearing-report` に共通形式JSONを送ると同じレポートをJSONで返します。

## 検証

```bash
python -m unittest -v test_mesh_core.py
python -m unittest -v test_visual_hull.py
python -m unittest -v test_shape_format.py
python -m unittest -v test_server_wearing.py
```

凹形状の三角化と面積、閉メッシュ、外向き体積、OBJ面、GLB header/chunk、無効輪郭を検証します。Blender等での見た目と人物への着装は別途確認が必要です。

4面テストでは整合した4投影のIoUが各100%になること、矛盾入力では100%未満になること、GLB header/chunkが有効なことを確認します。

## AtelIer の拡張として使う

AtelIer の拡張としても使えます。PowerShell で次を実行すると、拡張の置き場（`C:\ProgramData\AtelIer\extensions\3DDesigner\`）へ入ります。

```powershell
.\atelier_extension\install.ps1
```

AtelIer を起動すると「3Dデザイン」のメニューが出て、輪郭の形（長方形・円・三角形・L字）と幅・高さ・厚みを選ぶダイアログで、押し出しメッシュの投影プレビューを見ながら OBJ / GLB で保存できます。生成は `mesh_core.py` をそのまま使います（視覚殻は拡張には含みません）。
