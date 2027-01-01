"""Validate the exported 44x44 coordinates before opening the game."""

import json
from pathlib import Path

from coc_vision.schema import BUILDINGS, building_size

TRAPS = dict(
    bomb=1,
    spring_trap=1,
    giant_bomb=2,
    air_bomb=1,
    seeking_air_mine=1,
    skeleton_trap=1,
    tornado_trap=1,
    giga_bomb=2,
)


def size(name):
    return TRAPS[name] if name in TRAPS else building_size(name)


def validate_layout(data):
    if (
        not isinstance(data, dict)
        or type(data.get("version")) != int
        or data.get("version") != 1
        or data.get("grid_size") != 44
    ):
        raise ValueError("请选择字阵设计导出的阵眼 v1 JSON（44×44）")
    th = data.get("town_hall_level")
    if type(th) != int or not 1 <= th <= 19:
        raise ValueError("大本营等级无效")
    used = set()
    items = []
    walls = []

    def claim(x, y, n):
        if any(type(a) != int or not 0 <= a <= 44 - n for a in (x, y)):
            raise ValueError(f"坐标无效或越界 ({x},{y})")
        cells = {(x + i, y + j) for i in range(n) for j in range(n)}
        if cells & used:
            raise ValueError(f"位置重叠 {min(cells & used)}")
        used.update(cells)

    for field in ("walls", "buildings", "traps"):
        rows = data.get(field, [])
        if not isinstance(rows, list):
            raise ValueError(field + " 格式错误")
        for r in rows:
            if field == "walls":
                if not isinstance(r, list) or len(r) != 2:
                    raise ValueError("城墙坐标格式错误")
                claim(*r, 1)
                walls.append(tuple(r))
                continue
            if not isinstance(r, dict):
                raise ValueError("建筑或陷阱格式错误")
            name = r.get("type")
            x = r.get("tx")
            y = r.get("ty")
            if not isinstance(name, str) or name not in (
                TRAPS if field == "traps" else BUILDINGS
            ):
                raise ValueError(f"无法识别 {field} 类型 {name}")
            claim(x, y, size(name))
            items.append(dict(type=name, tx=x, ty=y))
    if not used:
        raise ValueError("阵型为空")
    if len(walls) > 350:
        raise ValueError("城墙超过 350 块")
    return items, walls


def import_layout(text, destination):
    data = json.loads(text.lstrip("\ufeff"))
    items, walls = validate_layout(data)
    buildings = [b for b in items if b["type"] not in TRAPS]
    traps = [b for b in items if b["type"] in TRAPS]
    th = data["town_hall_level"]
    clean = dict(
        version=1,
        grid_size=44,
        town_hall_level=th,
        buildings=buildings,
        traps=traps,
        walls=walls,
        source="wall-json-v1",
    )
    Path(destination).write_text(json.dumps(clean), encoding="utf8")
    return json.dumps(
        dict(th=th, count=len(buildings), walls=len(walls), traps=len(traps))
    )
