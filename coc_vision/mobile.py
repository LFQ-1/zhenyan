from __future__ import annotations

import json
import traceback
from pathlib import Path

import numpy as np
from PIL import Image

from coc_vision.detect.zoom import Looker

_pending: dict = {}


def prepare(image_path: str, names_json: str, size: int = 1280) -> bytes:
    from coc_vision.geometry.gridfit import anchor_table_for

    names = json.loads(names_json)
    image = Image.open(image_path).convert("RGB")
    looker = Looker(image, names, anchor_table_for(names), size)
    _pending.clear()
    _pending.update({"image": image, "path": image_path, "looker": looker})
    return _next_input(looker)


def _next_input(looker: Looker) -> bytes:
    array = looker.next()
    return b"" if array is None else array.astype("<f4").tobytes()


def step(output) -> bytes:
    looker = _pending["looker"]
    looker.take(np.frombuffer(bytes(output), dtype="<f4").reshape(1, 4 + len(looker.names), -1))
    return _next_input(looker)


def propose(image_path: str) -> str:
    from coc_vision.geometry.boundary import N, R, Boundary, find_boundary

    try:
        image = Image.open(image_path)
        width, height = image.size
        looker = _pending["looker"] if _pending.get("path") == image_path else None
        found = looker.projection if looker else None
        try:
            if found is not None:
                x, y = (float(v) for v in found.tile_to_pixel(N / 2, N / 2))
                boundary = Boundary(cx=x, cy=y, hw=N * float(found.matrix[0, 0]), score=0.0)
            else:
                boundary = find_boundary(image)
            auto = True
        except Exception:
            boundary, auto = None, False
        if boundary is None or not (0 <= boundary.cx <= width and 0 <= boundary.cy <= height):
            hw = min(0.36 * width, 0.45 * height / R)
            boundary, auto = Boundary(cx=width / 2, cy=height / 2, hw=hw, score=0.0), False
        sure = auto and found is not None and looker.placements == 1
        result = {"ok": True, "auto": auto, "sure": sure, "width": width, "height": height}
        result.update(boundary.to_dict())
        return json.dumps(result, ensure_ascii=False)
    except Exception as error:
        return json.dumps({"ok": False, "error": f"读图时出错：{error}"}, ensure_ascii=False)


def _as_json(work) -> str:
    try:
        return json.dumps(work(), ensure_ascii=False)
    except ValueError as error:
        return json.dumps({"ok": False, "error": str(error), "detail": traceback.format_exc()}, ensure_ascii=False)
    except Exception as error:
        return json.dumps(
            {"ok": False, "error": f"处理时出错：{error}", "detail": traceback.format_exc()}, ensure_ascii=False
        )


def finish(out_dir: str, boundary: str | None = None, wall_model=None) -> str:

    def work() -> dict:
        from coc_vision.geometry.boundary import Boundary

        if "looker" not in _pending:
            raise ValueError("还没有调用 prepare")
        aligned = Boundary.from_dict(json.loads(boundary)) if boundary else None
        return _recognize_and_render(_pending["image"], _pending["looker"].result(), out_dir, aligned, wall_model)

    return _as_json(work)


def locate(cls: str, x: float, y: float) -> str:

    def work() -> dict:
        from coc_vision.checklist import tile_at
        from coc_vision.detect.evidence import sunk_at
        from coc_vision.geometry.gridfit import RISING

        rec = _pending["rec"]
        meta, at = rec.layout.meta, (float(x), float(y))
        sunk = cls == RISING and rec.looks is not None and sunk_at(*at, rec.looks.raw, rec.looks.names, rec.table)
        tx, ty = tile_at(*at, cls, rec.projection, rec.table, [*meta.get("glow", ()), *meta.get("hints", ())], sunk)
        return {"ok": True, "tx": tx, "ty": ty}

    return _as_json(work)


def edit(edits_json: str, out_dir: str) -> str:

    def work() -> dict:
        from coc_vision.pipeline import revise

        if "rec" not in _pending:
            raise ValueError("还没有识别结果")
        rec = revise(_pending["image"], _pending["rec"], json.loads(edits_json))
        result = _render(_pending["image"], rec, out_dir)
        _pending["rec"] = rec
        return result

    return _as_json(work)


def _runner_of(wall_model):
    if wall_model is None:
        return None
    return lambda picture, around: np.frombuffer(
        bytes(wall_model.run(picture.astype("<f4").tobytes(), around.astype("<f4").tobytes())), "<f4").reshape(44, 44)


def _recognize_and_render(image: Image.Image, looks, out_dir: str, boundary=None, wall_model=None) -> dict:
    from coc_vision.pipeline import recognize

    table = _pending["looker"].table
    found = len(looks.detections)
    if found < 3:
        if boundary is not None:
            return _boundary_only(image, boundary, out_dir, found, table.town_hall)
        raise ValueError(f"只找到 {found} 个建筑，没法确定网格。"
                         f"请用缩到最小、能看到整个村庄的截图。目前的模型只认识 {table.town_hall} 本的建筑。")
    _pending["rec"] = recognize(image, looks=looks, table=table, boundary=boundary, wall_runner=_runner_of(wall_model))
    return _render(image, _pending["rec"], out_dir)


def _render(image: Image.Image, rec, out_dir: str) -> dict:
    from coc_vision.pipeline import render_outputs

    files = render_outputs(image, rec, out_dir)
    meta = rec.layout.meta
    glow = len(meta.get("glow", []))
    titles = {
        "0_地图边界.jpg": "第 0 步：对齐的地图边界（每 4 格一条线）",
        "1_检测框.jpg": "第 1 步：检测到的建筑",
        "2_占地叠加.jpg": f"第 2 步：换算到格子后的占地（橙框的请核对{'，金光处可能漏了一座' if glow else ''}）",
        "3_重绘.png": "第 3 步：重绘的阵型",
        "5_对地覆盖.png": "对地防御覆盖",
        "6_对空覆盖.png": "对空防御覆盖",
    }
    images = [{"title": title, "path": str(files[name])} for name, title in titles.items() if name in files]
    with open(files["report.txt"], encoding="utf-8") as f:
        report = f.read()
    summary = f"放进阵型 {len(rec.layout.buildings)} 座建筑、{len(rec.layout.walls)} 格城墙"
    if unsure := len(meta.get("doubtful", [])):
        summary += f"，其中 {unsure} 座请核对"
    if glow:
        summary += f"；{glow} 处可能漏了一座，图上打了金光"
    summary += f"；网格拟合残差 {rec.fit.rms:.2f} 格（{'可信' if rec.fit.reliable else '不可靠'}）"
    return {
        "ok": True,
        "summary": summary,
        "notes": rec.notes,
        "report": report,
        "images": images,
        "layout": str(files["layout.json"]),
        **{key: meta.get(key, empty) for key, empty in (("doubtful", []), ("missing", {}), ("glow", []), ("hints", []))},
    }


def _boundary_only(image: Image.Image, boundary, out_dir: str, found: int, town_hall: int | None) -> dict:
    from coc_vision.geometry.boundary import draw_boundary

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / "0_地图边界.jpg"
    draw_boundary(image, boundary).save(path, quality=90)
    return {
        "ok": True,
        "summary": f"只找到 {found} 个建筑，排不出阵型，下面只画出了对齐的地图边界。",
        "notes": [f"目前的检测模型只学过 {town_hall} 本的截图。"],
        "report": "",
        "images": [{"title": "对齐的地图边界（每 4 格一条线）", "path": str(path)}],
    }


def run_on_pc(image_path: str, model_path: str, meta_path: str, out_dir: str, boundary: str | None = None) -> dict:
    from coc_vision.detect.onnx_io import load_model_meta, make_onnxruntime_runner

    meta = load_model_meta(meta_path)
    run = make_onnxruntime_runner(model_path)

    def model(raw: bytes) -> bytes:
        return run(np.frombuffer(raw, dtype="<f4").reshape(1, 3, meta["size"], meta["size"])).astype("<f4").tobytes()

    raw = prepare(image_path, json.dumps(meta["names"]), meta["size"])
    while raw:
        raw = step(model(raw))
    return json.loads(finish(out_dir, boundary=boundary))


if __name__ == "__main__":
    import sys

    root = Path(__file__).resolve().parent.parent
    result = run_on_pc(
        sys.argv[1],
        str(root / "mobile_assets" / "detector.onnx"),
        str(root / "mobile_assets" / "detector.json"),
        sys.argv[2],
    )
    sys.stdout.reconfigure(errors="replace")
    print({k: v for k, v in result.items() if k not in ("report", "detail")})
