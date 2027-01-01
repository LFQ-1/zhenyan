import collections
import time

import audit
import edges
import pad
import place
import tray
import view
from bluecards import Cards
from quick import Again, Quick, drop, plan

from coc_vision.layout_import import TRAPS, size
from coc_vision.schema import BUILDINGS, building_size


def grid(im):
    for a in (11.18, 12.08, 11.8, 10.5, 12.4, 9.9, 13.1, 14):
        guess = view.fixed_view(710, 460 - 33 * a, a)
        result = view.lock_to_tiles(im, guess, "checker")
        vals = [v * 2 for v in view.to_fixed_view(result.projection)]
        print("grid", vals, "error", result.residual)
        if (
            result.residual < 0.06
            and abs(vals[0] - 1410) < 36
            and abs(vals[1] + 33 * vals[2] - 920) < 38
        ):
            return view.fixed_view(*vals)
    raise pad.Unsafe("请校准镜头")


def castle_slot(im, reader):
    from bluecards import Cards

    native = [
        x for x, k, n, d in reader.read(im) if n == "clan_castle" and 69 < x < 1330
    ]
    if len(native) == 1:
        return native[0]
    hits = Cards().strongholds(im)
    if "clan_castle" in hits:
        return hits["clan_castle"]
    if "town_hall" in hits:
        raise pad.Unsafe("已识别大本营，城堡蓝卡不清晰，请检查遮挡后重试")
    raise pad.Unsafe("未识别到城堡蓝卡，请检查建筑栏位置和遮挡")


class ImportedLayout(Quick):
    slow_eye = True

    @staticmethod
    def check_cards():
        Cards()

    def place_all(self, buildings, walls, *args, **kwargs):
        self.target_counts = collections.Counter(b["type"] for b in buildings)
        self.edge_totals = {}
        return super().place_all(buildings, walls, *args, **kwargs)

    def verify_batch(s, c, expect, who):
        # Only compare cards in the frame immediately preceding this batch.
        # A type at the right edge can continue outside the visible strip.
        attempted = collections.Counter(b["type"] for _, b in who)
        prior = getattr(s, "batch_row", ())
        totals = collections.Counter()
        for k, qty in expect.items():
            if k in s.first:
                totals[s.first[k][0]] += qty
        if prior:
            totals = collections.Counter()
            for x, k, n, q in prior:
                if n in attempted and 60 < x < 1330:
                    totals[n] += q or 1
            totals.subtract(attempted)
        previous = None
        for attempt in range(3):
            actual = collections.Counter()
            visible = [(x, k, n, q) for x, k, n, q in c if 60 < x < 1330]
            for x, k, n, q in visible:
                if n in attempted:
                    actual[n] += q or 1
            off = {n for n in attempted if actual[n] != totals[n]}
            if not off:
                return c
            signature = [(round(x / 5), n, q) for x, k, n, q in visible]
            if attempt < 2:
                previous = signature
                time.sleep(0.18)
                c = s.one_face(s.still())
                s.note_odd(c)
        if not prior and any(actual[n] > totals[n] + attempted[n] for n in off):
            raise Again("缺少摆放前的建筑栏记录")
        if not visible:
            raise Again("建筑栏不可见，请核对游戏画面")
        edge = max((v for v in prior if 60 < v[0] < 1330), default=None)
        if edge and edge[0] >= 1150 and edge[2] in off and signature == previous:
            n = edge[2]
            cards = [(x, k, q) for x, k, m, q in visible if m == n]
            old = {k for x, k, m, q in prior if m == n}
            fresh = (
                any(k not in old for x, k, q in cards)
                or actual[n] > totals[n] + attempted[n]
            )
            observed = len(s.placed[n]) + actual[n]
            if (
                fresh
                and actual[n] > totals[n]
                and observed <= s.target_counts[n]
                and all(k >= 0 and q for x, k, q in cards)
                and len({k for x, k, q in cards}) == len(cards)
            ):
                s.edge_totals[n] = max(s.edge_totals.get(n, 0), observed)
                s.refresh_slots = old | {k for x, k, q in cards}
                off.remove(n)
                print(
                    "右侧新分组",
                    n,
                    "可见",
                    actual[n],
                    "已发送",
                    len(s.placed[n]),
                    flush=True,
                )
        if not off:
            return c
        # Do not reuse uncertain cards. Remaining targets are kept for settle().
        if len(off) > 1 and (signature != previous or len(off) == len(attempted)):
            raise Again("多类建筑库存同时异常，请核对建筑栏")
        for n in sorted(off):
            name = BUILDINGS.get(n, {}).get("name_zh", n)
            print("库存差异", n, totals[n], actual[n], flush=True)
            s.deferred.add(n)
            s.trouble.append(
                f"{name}可见余量预计{totals[n]}，读到{actual[n]}，留待地图核对"
            )
            s.p.tell(name + "稍后核对，继续其他建筑")
        s.stock_review = ("库存待核对", tuple(sorted(s.deferred)))
        s.unsure = [*s.unsure, *sorted(off)]
        return c

    def quick_buildings(s, B):
        todo = collections.defaultdict(list)
        if s.leg:
            B = B + s.todo
        for b in sorted(B, key=lambda b: b["tx"] + b["ty"]):
            todo[b["type"]].append(b)
        if not s.leg:
            s.deferred = set()
            s.stock_review = None
            s.first = {}
            s.odd = []
            s.odd_mixed = False
            s.back = collections.Counter()
            s.placed = collections.defaultdict(list)
        spare = {}
        s.at_start = True
        placed = s.placed
        quiet = 0
        who = []
        s.rest = {}
        was = getattr(s, "strip", None)
        expect = (
            {k: 0 for k, n in enumerate(s.t.names) if n.startswith("wall")}
            if s.walls_out
            else None
        )
        whole = False
        for lap in (0, 1):
            for _ in range(80):
                if s.p.hit():
                    s.recover()
                    spare = {}
                    was = expect = None
                    quiet = 0
                    s.at_start = True
                back = s.back.copy()
                c = s.one_face(s.still(was=was, expect=expect))
                strange = False
                s.note_odd(c)
                if who and expect and not s.p.hit():
                    s.refresh_slots = set()
                    c = s.verify_batch(c, expect, who)
                    for key in s.refresh_slots:
                        spare.pop(key, None)
                who = []
                if s.moved() and not s.p.hit():
                    raise Again("摆建筑的时候地图被拖动了，前面的都偏了")
                jump = s.blocked(c, todo)
                if jump:
                    for i, (x, k, n, q) in enumerate(c):
                        if (
                            k < 0
                            or n in ("?", "其他")
                            or n.startswith("wall")
                            or not 60 < x < 1330
                        ):
                            continue
                        s.first.setdefault(k, (n, q or 1))
                        if i < jump:
                            spare.setdefault(k, q or 1)
                    print(f"  栏里左边 {jump} 格这一屏不放，翻过去", flush=True)
                    try:
                        tray.scroll(s.p, -2 * jump * tray.PITCH)
                        was = expect = None
                        s.at_start = False
                    except pad.Touched:
                        pass
                    continue
                trap = min((x for x, _, n, _ in c if n == "其他"), default=1e9)
                for x, k, n, q in reversed(c):
                    if (
                        n in s.deferred
                        or n == "其他"
                        or n.startswith("wall")
                        or not 60 < x < 1330
                    ):
                        continue
                    if n == "?" or k < 0:
                        strange = strange or x < trap
                        continue
                    if k in spare:
                        if (q or 1) > spare[k]:
                            s.back[n] += (q or 1) - spare[k]
                            spare[k] = q or 1
                        continue
                    s.first.setdefault(k, (n, q or 1))
                    take = min(q or 1, len(todo[n]))
                    use, todo[n] = todo[n][:take], todo[n][take:]
                    spare[k] = (q or 1) - take
                    who += [(x, b) for b in use]
                    placed[n] += use
                print(
                    "  栏",
                    [f"{n}{q or 1}@{x:.0f}" for x, k, n, q in c],
                    "放",
                    len(who),
                    flush=True,
                )
                if who:
                    s.batch_row = tuple(c)
                    try:
                        s.p.many(
                            [
                                drop(
                                    s.G,
                                    2 * x,
                                    building_size(b["type"]),
                                    b["tx"],
                                    b["ty"],
                                )
                                for x, b in who
                            ],
                            "连放建筑",
                        )
                        getattr(s, "on_batch", lambda rows: None)([b for _, b in who])
                    except pad.Touched as e:
                        undone = [b for _, b in who[e.done :]]
                        n = undone[0]["type"] if undone else None
                        had = sum(q or 1 for _, _, m, q in c if m == n) - sum(
                            b["type"] == n for _, b in who[: e.done]
                        )
                        first = s.at_start
                        s.back = back
                        s.recover()
                        c = s.still()
                        now = sum(q or 1 for _, _, m, q in c if m == n)
                        if undone and first and now < had and (now or had == 1):
                            undone = undone[1:]
                        for b in reversed(undone):
                            placed[b["type"]].remove(b)
                            todo[b["type"]].insert(0, b)
                        spare = {}
                        was = expect = None
                        quiet = 0
                        s.at_start = True
                        continue
                    was = s.strip
                    expect = dict(spare)
                    continue
                was = expect = None
                s.rest = {}
                for _, k, n, q in c:
                    if n not in ("?", "其他"):
                        s.rest[n] = s.rest.get(n, 0) + (q or 1)
                whole = any(n == "其他" for _, _, n, _ in c)
                if not any(todo.values()) or whole:
                    break
                if s.p.hit():
                    continue
                try:
                    tray.scroll(s.p, -1150)
                    quiet += 1
                    s.at_start = False
                except pad.Touched:
                    continue
                if quiet > 12:
                    break
            if lap or not s.last_leg:
                break
            s.know_odd(whole and not getattr(s.p, "disturbed", 0))
            if sum(len(todo[n]) for n in {*s.new_look}) <= 2:
                break
            try:
                tray.home(s.p)
            except pad.Touched:
                pass
            spare = {}
            was = expect = None
            quiet = 0
            who = []
            whole = False
            s.at_start = True
        if s.last_leg and any(todo.values()) and strange and not s.new_look:
            s.trouble.append(
                "有建筑没放上，栏里又有不认识的图标：可能升级或换了皮肤，跑一次 python autoplace/learn.py --save"
            )
        s.lap(f"建筑 {sum(map(len, placed.values()))} 座")
        s.placed = placed
        s.todo = [b for v in todo.values() for b in v]

    def placement_frame(s, name, tx, ty):
        im = s.p.half()
        if name == "town_hall" and tx + ty >= 76 and s.p.halved:
            # Read the map before the split view overlays the fixed bottom hint.
            bridge = s.p.b
            box = (1100, 1120, 1700, 1440)
            im = im.copy()
            im.paste(bridge.piece(bridge.eye, bridge.map_at, box, 2), (550, 560))
        return im

    def _put(s, name, n, tx, ty):
        s.p.aim(s.px(tx + n / 2 + place.off(n), ty + n / 2 + place.off(n)))
        x = s.t.find(s.p, name)
        if x is None:
            return "没有了"
        R = place.Ruler(s.G, n)
        before = s.placement_frame(name, tx, ty)
        s.stats["抓放"] += 1
        cell = s.t.cell
        left = s.num.read(before, x / 2)
        old = s.book.get(cell)
        if old and left is not None and left > old[0]:
            s.t.gone.discard(name)
            s.bounced += [q for q in old[1] if q and q not in s.bounced]
            s.trouble.append(f"弹回来了，是这两座里的一座 {old[1]}")
        s.p.touch(f"d 0 {x:.0f} 1690;w 60", f"抓 {name} {tx},{ty}")
        cur = s.holding = (x, 1400)
        place.move(s.p, (x, 1690), cur, settle=0, wiggle=0)
        fu, fv = tx + n / 2 + place.off(n), ty + n / 2 + place.off(n)
        calm = False
        for k in range(6):
            q = s.px(fu, fv)
            place.move(s.p, cur, q, settle=50 if k == 0 else 90)
            cur = s.holding = q
            im = s.placement_frame(name, tx, ty)
            f = R.find(im, (tx, ty), before=before)
            if f[0] < 0.24 or f[0] - f[3] < 0.08:
                time.sleep(0.12)
                continue
            if (f[1], f[2]) == (tx, ty):
                g, r = R.color(im, tx, ty)
                if k < 3 and (R.tie or (n > 1 and max(g, r) < 0.2)):
                    if k == 0 or not calm:
                        calm = True
                        continue
                if r > 0.3 and g < 0.08 and n > 1:
                    place.move(s.p, cur, place.OUTSIDE, wiggle=2)
                    s.p.raw("u 0", "放不下，拿到外面松手")
                    s.holding = None
                    time.sleep(0.3)
                    place.deselect(s.p)
                    im.save(pad.RUN + f"/红_{name}_{tx}_{ty}.png")
                    return "红"
                if n > 1 and max(g, r) < 0.05:
                    s.trouble.append(
                        f"{name} ({tx},{ty}) 放的时候看不见占地块，可能被前面的挡住"
                    )
                s.p.raw("w 30;u 0", "放")
                s.holding = None
                time.sleep(0.08)
                if left is not None:
                    s.book[cell] = (
                        left - 1,
                        ((name, n, tx, ty), old[1][0] if old else None),
                    )
                return "ok"
            s.stats["纠正"] += 1
            fu += tx - f[1]
            fv += ty - f[2]
        im.save(pad.RUN + f"/没看准_{name}_{tx}_{ty}.png")
        place.move(s.p, cur, place.OUTSIDE, wiggle=2)
        s.p.raw("u 0", "没看准，拿到外面松手")
        s.holding = None
        time.sleep(0.3)
        place.deselect(s.p)
        return "没看准"

    def settle(self, buildings, walls):
        missed, left, uncertain = super().settle(buildings, walls)
        self.checked_sites = {
            (b["type"], b["tx"], b["ty"]) for b in buildings if b not in self.todo
        } - set(uncertain)
        if self.kinds:
            self.stock_review = ("库存待核对", tuple(sorted(self.kinds)))
        return missed, left, uncertain

    def wall_row(self):
        from bluecards import Cards

        if not hasattr(self, "wall_cards"):
            self.wall_cards = Cards()
        row = self.still()
        if not row or abs(row[0][0] - tray.FIRST) > 10:
            return []
        self.wall_empty = False
        if abs(row[0][0] - tray.FIRST) <= 10:
            c = round(row[0][0])
            kind, d, gap = self.wall_cards.rank(
                self.view.crop((c - 69, 771, c + 69, 913))
            )
            self.wall_empty = (
                kind in ("town_hall", "clan_castle") and d < 30 and gap >= 6
            )
        result = []
        for i, (x, k, name, q) in enumerate(row):
            if abs(x - tray.FIRST - i * tray.PITCH) > 10:
                break
            if name == "?":
                c = round(x)
                card, d, gap = self.wall_cards.rank(
                    self.view.crop((c - 69, 771, c + 69, 913))
                )
                if card != "wall" or d >= 26 or gap < 6:
                    break
                name = f"wall_slot_{i}"
            if not name.startswith("wall"):
                break
            if not q or q > 350:
                return []
            result.append((float(x), name, q))
        if sum(q for _, _, q in result) > 350:
            return []
        return result

    def wall_stock(self, must=True):
        self.wall_unreadable = False
        for attempt in range(4):
            if self.p.hit():
                self.recover()
            self.wall_empty = False
            a = self.wall_row()
            if not must and not a and self.wall_empty:
                time.sleep(0.12)
                self.wall_empty = False
                if not self.wall_row() and self.wall_empty and not self.p.hit():
                    return {}
            if a:
                time.sleep(0.12)
                b = self.wall_row()
                if (
                    len(a) == len(b)
                    and all(
                        abs(x - y) <= 2 and n == m and q == r
                        for (x, n, q), (y, m, r) in zip(a, b)
                    )
                    and not self.p.hit()
                ):
                    stock = {n: [2 * x, q] for x, n, q in b}
                    if len(stock) == len(b):
                        return stock
            if attempt < 3:
                try:
                    tray.fling(self.p)
                    time.sleep(0.4)
                except pad.Touched:
                    self.recover()
        if not must:
            self.wall_unreadable = True
            print("剩余城墙库存无法确认", flush=True)
            return {}
        raise pad.Unsafe("城墙库存未读稳，请将建筑栏滑到最左端并移开遮挡首张蓝卡的浮窗")

    def read_stock(self, name):
        if name.startswith("wall_slot_"):
            return next((q for _, n, q in self.wall_row() if n == name), None)
        return super().read_stock(name)

    def area(self):
        self.eye.join()
        p = self.p
        p.pinch(1400, 1000, 800, 180)
        time.sleep(1)
        im = p.half()
        g = grid(im)
        x = castle_slot(im, self.t)
        view.adopt(im, *view.to_fixed_view(g))
        for attempt in range(4):
            offset = edges.check(p, g, 2 * x)
            if offset == (0, 0):
                break
            if offset is None:
                raise pad.Unsafe("外圈识别失败，请关闭游戏上方的悬浮窗")
            g = view.nudge(*offset)
        else:
            raise pad.Unsafe("外圈核对未通过")
        ox, oy, a = view.to_fixed_view(g)
        view.adopt(p.half(), ox, oy, a)
        self.G = view.center(p, g)
        self.fits()
        self.save_cam()
        self.G0 = self.Gb = self.G
        self.lap("地图核对成功")


def wall_total(stock):
    return sum(q for _, q in stock.values())


def finish_walls(s, cells, stock, limit):
    # Only acknowledge a single drag after inventory drops by exactly one.
    left = list(cells)
    for cell in cells:
        if limit <= 0 or not stock:
            break
        for attempt in range(2):
            x, _ = max(stock.values(), key=lambda pair: pair[0])
            before = wall_total(stock)
            s.p.check()
            s.p.many([drop(s.G, x, 1, *cell)], "逐块核对城墙")
            time.sleep(0.18)
            stock = s.wall_stock(False)
            delta = before - wall_total(stock)
            if s.wall_unreadable or delta not in (0, 1):
                return left, stock
            if delta == 1:
                left.remove(cell)
                if hasattr(s, "on_walls"):
                    s.on_walls([cell])
                limit -= 1
                break
            place.deselect(s.p)
    return left, stock


def wall_leg(s, cells, road):
    if not hasattr(s, "wall_row"):
        return s.quick_walls(cells, road)
    if len(cells) <= 10:
        stock = s.wall_stock(not s.leg)
        if not s.leg:
            s.wall_have = wall_total(stock)
        return finish_walls(s, cells, stock, len(cells))[0]
    before = wall_total(s.wall_stock(False)) if s.leg else None
    missed = s.quick_walls(cells, road)
    if before is None:
        before = s.wall_have
    place.deselect(s.p)
    tray.home(s.p)
    stock = s.wall_stock(False)
    if s.wall_unreadable:
        s.wall_warning = "城墙余量未读稳"
        return missed
    extra = wall_total(stock) - max(0, before - len(cells))
    if extra < 0 or extra > len(cells):
        s.wall_warning = "城墙库存变化异常"
        return missed
    if extra:
        scores = audit.detail(s.p.shot(), s.G, cells)
        blanks = [c for c in cells if scores[c] < 15 and not audit.hidden(s.G, c)]
        targets = list(dict.fromkeys(list(missed) + sorted(blanks, key=scores.get)))
        if len(targets) == extra and extra <= 10:
            return finish_walls(s, targets, stock, extra)[0]
        s.wall_warning = f"城墙库存多出 {extra} 块，缺口位置待核对"
    return missed


def place_json(s, items, walls, *, batch=False):
    cards = Cards()
    rows = [x + y for x, y in walls] + [b["tx"] + b["ty"] for b in items]
    ends = [x + y + 2 for x, y in walls] + [
        b["tx"] + b["ty"] + 2 * size(b["type"]) for b in items
    ]
    view.now["rows"] = (min(rows), max(ends))
    s.mark_t = time.time()
    s.laps = []
    s.wipe()
    s.area()
    missed = []
    if walls:
        parts = s.halves([], walls) if s.p.halved else [([], walls, [])]
        for leg, (_, w, single) in enumerate(parts):
            if not w and not single:
                continue
            if s.p.halved:
                tray.home(s.p)
                s.p.turn(leg)
            s.leg = int(hasattr(s, "wall_have"))
            chains, small = plan(w)
            missed.extend(wall_leg(s, w + single, (chains, small + single)))
        place.deselect(s.p)
    if batch:
        failed = []
        uncertain = []
        for phase in (False, True):
            group = [b for b in items if (b["type"] in TRAPS) == phase]
            if not group:
                continue
            remaining, checks = batch_extras(s, group)
            failed.extend((b, "未找到可靠匹配") for b in remaining)
            uncertain.extend(checks)
        return missed, failed, uncertain
    pending = list(items)
    failed = []
    if pending:
        tray.home(s.p)
        old = s.t.find

        def find(p, name):
            for x, kind, dist in cards.scan(p.half()):
                if kind == name and dist < 32 and abs(x - slot) < 6:
                    s.t.cell = (name, round(x))
                    return 2 * x
            return None

        s.t.find = find
        try:
            for phase in (False, True):
                if not any((b["type"] in TRAPS) == phase for b in pending):
                    continue
                if phase:
                    tray.home(s.p)
                last = None
                for _ in range(len(items) + 24):
                    targets = {
                        b["type"] for b in pending if (b["type"] in TRAPS) == phase
                    }
                    if not targets:
                        break
                    im = s.p.half()
                    row = list(cards.scan(im))
                    native = {round(x): kind for x, k, kind, d in s.t.read(im)}
                    hit = next(
                        (
                            (x, n)
                            for x, n, d in row
                            if n in targets
                            and d < 32
                            and (
                                native.get(round(x)) == n
                                or (
                                    n in TRAPS and native.get(round(x)) in ("?", "其他")
                                )
                                or (
                                    native.get(round(x)) == "?"
                                    and n
                                    not in (
                                        "squad_barracks",
                                        "pet_house",
                                        "hero_banner",
                                    )
                                    and d < 23
                                )
                            )
                        ),
                        None,
                    )
                    if not hit:
                        key = [(round(x), n) for x, n, d in row]
                        if key == last:
                            break
                        last = key
                        tray.scroll(s.p, -1350)
                        time.sleep(0.45)
                        continue
                    last = None
                    slot, name = hit
                    b = next(q for q in pending if q["type"] == name)
                    result = s.put(name, size(name), b["tx"], b["ty"])
                    pending.remove(b)
                    if result != "ok":
                        failed.append((b, result))
                    print(name, b["tx"], b["ty"], result, flush=True)
                    time.sleep(0.18)
        finally:
            s.t.find = old
    return (
        missed,
        failed + [(b, "未找到可靠匹配") for b in pending],
        ["试摆后请核对实际位置和库存"],
    )


def plan_cards(pending, slots):
    """Use each visible stack at most once, rightmost first like Quick.quick_buildings."""
    from collections import defaultdict, deque

    todo = defaultdict(deque)
    for b in sorted(pending, key=lambda b: b["tx"] + b["ty"]):
        todo[b["type"]].append(b)
    batch = []
    for x, name, count in reversed(slots):
        if not count or count < 1:
            continue
        for _ in range(min(count, len(todo[name]))):
            batch.append((x, todo[name].popleft()))
    return batch


def visible_cards(im, cards, native, targets):
    for x in tray.cells(im):
        if not 69 < x < 1330:
            continue
        c = round(x)
        if c not in native:
            continue
        kind, q = native[c]
        name, d, gap = cards.rank(im.crop((c - 69, 771, c + 69, 913)))
        if name not in targets or d >= 32 or not q:
            continue
        # Compare against the next distinct building, not another level of this one.
        if (
            kind == name
            or (kind in ("?", "其他") and gap >= 8 and d < 30)
            or (
                kind == "?"
                and d < 23
                and gap >= 3
                and name not in ("hero_banner", "pet_house", "squad_barracks")
            )
        ):
            yield x, name, q


def extra_cards(s, cards, targets):
    native = {round(x): (name, q) for x, _, name, q in s.still()}
    return list(visible_cards(s.view, cards, native, targets)), tuple(native.items())


def batch_extras(s, items):
    from collections import Counter

    from quick import drop

    cards = Cards()
    pending = list(items)
    uncertain = []
    tray.home(s.p)
    last = None
    for _ in range(len(items) + 24):
        if not pending:
            break
        targets = {b["type"] for b in pending}
        slots, key = extra_cards(s, cards, targets)
        batch = plan_cards(pending, slots)
        if not batch:
            if last == key:
                break
            last = key
            tray.scroll(s.p, -1350)
            time.sleep(0.3)
            continue
        last = None
        if s.moved():
            raise RuntimeError("地图已移动，停止批量摆放，请核对位置")
        # Do not keep using old tray coordinates after a stack disappears.
        ops = [drop(s.G, 2 * x, size(b["type"]), b["tx"], b["ty"]) for x, b in batch]
        s.p.many(ops, "字阵连放")
        if hasattr(s, "on_batch"):
            s.on_batch([b for _, b in batch])
        for _, b in batch:
            pending.remove(b)
        sent = Counter(b["type"] for _, b in batch)
        print("字阵连放", dict(sent), flush=True)
        after, _ = extra_cards(s, cards, set(sent))
        for name, n in sent.items():
            stock = sum(q or 0 for _, k, q in slots if k == name)
            left = sum(q or 0 for _, k, q in after if k == name)
            if left > stock - n:
                uncertain.append((name, "库存未按预期减少，请核对", left - (stock - n)))
    return pending, uncertain


def first_pass(s, items, walls, th):
    import main

    if th != 19:
        return place_json(s, items, walls, batch=True)
    buildings = [b for b in items if b["type"] not in TRAPS]
    if not buildings or not walls:
        return place_json(s, items, walls, batch=True)
    # Use the same wall, building, split-screen and audit passes as the image catalog.
    known = set(s.t.names)
    regular = [b for b in buildings if b["type"] in known]
    extras = [b for b in items if b["type"] in TRAPS or b["type"] not in known]
    if not regular:
        return place_json(s, items, walls)
    bad, left, odd = main.quick_try(s, regular, walls, False)
    failed = [(dict(type=k, tx=x, ty=y), reason) for k, x, y, reason in left]
    uncertain = list(odd)
    if getattr(s, "stock_review", None) and not getattr(s, "clean", False):
        uncertain.append(s.stock_review)
    if extras:
        s.p.tell(f"蓝卡批量摆放 {len(extras)} 个")
        remaining, unsure = batch_extras(s, extras)
        uncertain.extend(unsure)
        failed.extend((b, "未找到可靠匹配") for b in remaining)
        s.lap("蓝卡批量摆放")
    return bad, failed, uncertain


# Only substitute buildings whose footprints and function are compatible.
UPGRADE = {"super_wizard_tower": "wizard_tower"}
FILL = ("revenge_tower", "crafted_defense")
ZH = dict(
    zip(
        TRAPS,
        (
            "炸弹",
            "弹簧",
            "巨型炸弹",
            "空中炸弹",
            "搜空地雷",
            "骷髅陷阱",
            "飓风陷阱",
            "巨型炸弹",
        ),
    )
)


def label(name):
    return ZH.get(name) or BUILDINGS.get(name, {}).get("name_zh", name)


def footprint(b):
    n = size(b["type"])
    return {
        (x, y) for x in range(b["tx"], b["tx"] + n) for y in range(b["ty"], b["ty"] + n)
    }


def spare_site(name, occupied):
    n = size(name)
    for edge in range(22):
        for i in range(edge, 45 - n - edge):
            end = 44 - n - edge
            for x, y in ((edge, i), (end, i), (i, edge), (i, end)):
                b = dict(type=name, tx=x, ty=y)
                if occupied.isdisjoint(footprint(b)):
                    return b


def precise_put(s, cards, name, b):
    # A split-screen turn can move the tray. Match the card again after aiming.
    old = s.t.find

    def find(p, target):
        slots, _ = extra_cards(s, cards, {target})
        if not slots:
            return None
        x = slots[-1][0]
        s.t.cell = ("repair", target, round(x))
        return 2 * x

    s.t.find = find
    s.t.gone.discard(name)
    try:
        return s.put(name, size(name), b["tx"], b["ty"])
    finally:
        s.t.find = old


def repair(s, items, walls, failed, uncertain):
    from collections import Counter

    cards = Cards()
    missing = [b for b, _ in failed]
    occupied = set(walls)
    for b in items:
        occupied.update(footprint(b))
    targets = {b["type"] for b in items}
    allow_fill = len(items) >= 60 and bool(walls) and "town_hall" in targets
    scan = targets | set(UPGRADE) | (set(FILL) if allow_fill else set())
    tried = set()
    notes = []
    repaired = set()
    reasons_by_type = {}
    attempts = 0
    s.p.tell("复查仓库 · 补放遗漏建筑")
    tray.home(s.p)
    last = None
    for _ in range(32):
        slots, key = extra_cards(s, cards, scan)
        chosen = None
        # First use exact targets. Only then use upgraded cards or spare sites.
        for mode in ("exact", "upgrade", "retry", "fill"):
            for x, name, q in slots:
                if not q:
                    continue
                if mode == "fill":
                    if not allow_fill or name not in FILL or name in targets:
                        continue
                    b = spare_site(name, occupied)
                    if b is None:
                        notes.append(label(name) + "无空位")
                        continue
                    candidates = [b]
                elif mode == "upgrade":
                    if name not in UPGRADE or name in targets:
                        continue
                    candidates = [
                        b
                        for b in missing
                        if b["type"] == UPGRADE[name] and size(name) == size(b["type"])
                    ]
                elif mode == "retry":
                    if name in UPGRADE and name not in targets:
                        continue
                    checked = getattr(s, "checked_sites", set())
                    candidates = [
                        b
                        for b in items
                        if b["type"] == name
                        and b not in missing
                        and (name, b["tx"], b["ty"]) not in checked
                    ]
                else:
                    candidates = [b for b in missing if b["type"] == name]
                for b in candidates:
                    token = (name, b["tx"], b["ty"])
                    if token in tried:
                        continue
                    chosen = (mode, name, b, token)
                    break
                if chosen:
                    break
            if chosen:
                break
        if not chosen:
            if last == key:
                break
            last = key
            tray.scroll(s.p, -1350)
            continue
        if attempts >= 16:
            break
        last = None
        mode, name, b, token = chosen
        tried.add(token)
        attempts += 1
        if s.moved():
            raise RuntimeError("地图已移动，停止补放")
        s.p.tell("补放 · " + label(name))
        stock = sum(q for _, k, q in slots if k == name)
        result = precise_put(s, cards, name, b)
        if result != "ok":
            reasons_by_type[b["type"]] = {
                "红": "位置受阻",
                "没有了": "未再次找到蓝卡",
                "没看准": "落点不确定",
            }.get(result, "需人工核对")
            if mode == "fill":
                notes.append(label(name) + "未能补空位")
            continue
        time.sleep(0.22)
        after, _ = extra_cards(s, cards, {name})
        if sum(q for _, k, q in after if k == name) >= stock:
            reasons_by_type[b["type"]] = "库存未减少"
            notes.append(label(name) + "库存未减少")
            continue
        if mode == "fill":
            occupied.update(footprint(b))
            notes.append("空位补放" + label(name))
        else:
            if b in missing:
                missing.remove(b)
            repaired.add(name)
            if mode == "upgrade":
                notes.append("法师塔改用超级法师塔")
            if hasattr(s, "on_batch"):
                s.on_batch([b])
        print("补放", name, mode, token, flush=True)
    # Count surviving cards separately from unattempted coordinates.
    tray.home(s.p)
    slots, _ = extra_cards(s, cards, scan)
    remaining = Counter()
    for _, name, q in slots:
        remaining[name] += q
    unresolved = Counter(b["type"] for b in missing)
    checks = [
        v
        for v in uncertain
        if not (isinstance(v, tuple) and v and v[0] in repaired and not remaining[v[0]])
    ]
    for name, n in remaining.items():
        if n > unresolved[name]:
            checks.append((name, "仓库仍有剩余", n - unresolved[name]))
    reasons = [
        f"{label(k)}×{n}（{reasons_by_type.get(k, '未发现可用蓝卡')}）"
        for k, n in unresolved.items()
    ]
    reasons.extend(
        f"{label(k)}×{n - unresolved[k]}（库存剩余）"
        for k, n in remaining.items()
        if n > unresolved[k]
    )
    for v in checks:
        if (
            isinstance(v, tuple)
            and len(v) == 3
            and v[1] == "库存未按预期减少，请核对"
            and not remaining[v[0]]
        ):
            reasons.append(f"{label(v[0])}×{v[2]}（库存变化待核对）")
    s.repair_detail = " · ".join(dict.fromkeys(reasons + notes))
    return [
        (b, reasons_by_type.get(b["type"], "未发现可用蓝卡")) for b in missing
    ], checks


def place_library(s, items, walls, th=19):
    bad, failed, odd = first_pass(s, items, walls, th)
    if items and getattr(s, "final_audit", True):
        failed, odd = repair(s, items, walls, failed, odd)
    if getattr(s, "wall_warning", None):
        odd = list(odd) + [s.wall_warning]
        s.repair_detail = (
            getattr(s, "repair_detail", "") + " " + s.wall_warning
        ).strip()
    return bad, failed, odd
