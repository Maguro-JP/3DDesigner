"""AtelIer が 3DDesigner の部品として読む置き場（AtelIer の atelier/specialties.py）。

ここのファイルは `atelier.solid.<名前>` として読まれる。AtelIer は次の 3 行を動かさずに読むので、数をそのまま書く。
"""
API = 1              # 口の版。AtelIer の atelier/specialties.py の api と同じ物だけが読まれる
REVISION = 2         # 中身の版。部品を変えたら 1 つ上げる
NEEDS = "0.1.512"    # 要る AtelIer の版
