# 共通形状形式 designer3d.shape.v1

パネル・境界・縫い合わせ関係を1つのJSONで表す共通形式です。実装は `shape_format.py`、検証は `test_shape_format.py` です。

## 座標と単位

- 単位は mm 固定です。
- パネル輪郭は mesh_core と同じ約束です：x は右、輪郭面では y は下向き。押し出すと y は上向きに反転し、z が奥行になります（`mesh_core.extruded_mesh` と同じ3D空間）。
- パネルは輪郭を `depth` だけ押し出し、`placement.offset`（輪郭面内の平行移動）と `placement.z`（押し出し軸方向の移動）で配置します。パネルが占める z は [z, z+depth] です。

## スキーマ

```json
{
  "schema": "designer3d.shape.v1",
  "unit": "mm",
  "panels": [
    {"id": "torso", "role": "body",
     "outline": [[-150, 0], [150, 0], [150, 500], [-150, 500]],
     "depth": 30, "placement": {"offset": [0, 0], "z": 0}},
    {"id": "front", "role": "garment",
     "outline": [[-160, -10], [0, -10], [0, 510], [-160, 510]],
     "depth": 10, "placement": {"offset": [0, 0], "z": 35}},
    {"id": "back", "role": "garment",
     "outline": [[0, -10], [160, -10], [160, 510], [0, 510]],
     "depth": 10, "placement": {"offset": [0, 0], "z": 35}}
  ],
  "boundaries": [
    {"id": "front.right", "panel": "front", "from": 1, "to": 2},
    {"id": "back.left", "panel": "back", "from": 3, "to": 0}
  ],
  "seams": [
    {"id": "center", "a": "front.right", "b": "back.left"}
  ]
}
```

- `panels[].role` は `body`（人物側）か `garment`（衣服側）です。
- `boundaries` は、パネル輪郭の頂点インデックス `from` から `to` までを輪郭の順序に沿って辿る辺の連なりです（末尾を回り込む指定も可）。側面や肩線など、名前を付けたい辺に使います。
- `seams` は境界同士の縫い合わせです。縫う2境界の長さが許容差（2mm または長い方の5%の大きい方）を超えて違う文書は、データの誤りとして拒否します。

## 変換

- `from_fashion_shape(data)`：FashionDesigner の `fashiondesigner.shape.v2`（単一輪郭）を garment パネル1枚の共通形式に変換します。任意の `depth` (mm) を保持し、古いファイルでは 10 mm、呼び出し側が明示した `depth=` があればその値を使います。ブラウザーの押し出し画面は厚みを入力欄へ読み込み、手動で変更できます。境界は輪郭の最初の頂点から最後の頂点までで、閉じ辺（最後→最初）は含みません（`from` と `to` が同じ境界は仕様上作れないため）。
- `parametric_body(measurements)`：計測値（身長・胸幅・胸の厚み・頭の半径・脚幅・脚の厚み）から、胴・頭・両脚のプリミティブな押し出しパネルでできた body を返します。人体モデルではありません。
- `merge_documents(...)`：body 文書と garment 文書を1つにまとめます（id の重複は拒否）。

## 着装検証 verify_wearing

各パネルを mesh_core で閉メッシュ化し、衣服パネルの頂点と面重心をサンプルとして人物メッシュとの関係を測ります。

- パネル対ごと：内部に入ったサンプル数、貫通の有無、最小クリアランス（内部のサンプルがある場合は表面までの距離の負値＝貫通の深さの目安）。
- 縫い目ごと：縫い合わせた2境界ポリライン間の最大サンプル距離（gap）と、許容差（既定1mm）以内に収まるか。
- `ok` は「貫通なし、かつ全縫い目が許容差内」のときだけ true です。

サンプリングによる検査です。サンプルとサンプルの間で辺が体を横切る場合は見落とすことがあります。布の垂れ・伸び・実際の布厚はモデル化していません。

サーバーでは `POST /api/wearing-report` に共通形式JSONを送ると、この検証レポートをJSONで返します（不正な文書は400）。
