"""Renders every picture of the building manual and writes docs/building_manual.md.

Everything is generated from the CAD assembly, so pictures, part numbers and
the bill of materials cannot drift apart from the model.
"""

from __future__ import annotations

import math
from pathlib import Path

import cadquery as cq

from . import assembly as A
from . import geom as g
from . import params as P
from . import parts_base as B
from . import parts_core as K
from . import parts_shell as S
from . import render as R
from .manual_text import BOM_NOTES, HORN_RELEASE_SIDE, HORN_REST_SIDE, STEPS, manual_markdown

SIZE = (1600, 1200)


# --------------------------------------------------------------------------
# scene helpers
# --------------------------------------------------------------------------
def numbers(items: list[A.Item]) -> dict[str, int]:
    """BOM position of every item (stable: order of assembly.build())."""
    return {it.key: i + 1 for i, it in enumerate(items) if it.key != "tonie"}


def centre(item: A.Item, offset=(0.0, 0.0, 0.0)) -> tuple[float, float, float]:
    bb = item.shape().BoundingBox()
    return ((bb.xmin + bb.xmax) / 2 + offset[0], (bb.ymin + bb.ymax) / 2 + offset[1], (bb.zmin + bb.zmax) / 2 + offset[2])


def scene(items, keys=None, lift=None, ghost=(), keep=None, hide=()) -> tuple[R.Scene, dict[str, tuple[float, float, float]]]:
    """Build a render scene.  ``lift`` maps keys to displacement vectors;
    ``ghost`` keys are drawn translucent; ``keep`` clips everything (section)."""
    lift = lift or {}
    sc = R.Scene()
    anchors = {}
    for it in items:
        if (keys is not None and it.key not in keys) or it.key in hide:
            continue
        off = lift.get(it.key, (0.0, 0.0, 0.0))
        bodies = it.bodies
        if any(off):
            bodies = [(g.move(s, *off), c) for s, c in bodies]
        if keep is not None:
            bodies = R.clip(bodies, keep)
            if not bodies:
                continue
        if it.key in ghost:
            sc.add(bodies, opacity=0.16, edges=False)
        else:
            sc.add(bodies)
        anchors[it.key] = centre(it, off)
    return sc, anchors


def shot(path: Path, sc: R.Scene, cam: R.Camera, anchors=None, nums=None, size=SIZE) -> None:
    px = R.render(sc, path, cam, size=size, anchors=anchors if nums else None)
    if nums:
        R.callouts(path, px, {k: v for k, v in nums.items() if k in px})


# --------------------------------------------------------------------------
# pictures
# --------------------------------------------------------------------------
def render_overview(img: Path) -> list[Path]:
    out = []
    items = A.build()
    sc, _ = scene(items)
    p = img / "hero_closed.png"
    shot(p, sc, R.Camera(azimuth=28, elevation=14, zoom=1.0))
    out.append(p)
    p = img / "back_closed.png"
    shot(p, sc, R.Camera(azimuth=197, elevation=5, zoom=1.0))
    out.append(p)
    sc, _ = scene(A.build(with_tonie=True))
    p = img / "hero_tonie.png"
    shot(p, sc, R.Camera(azimuth=24, elevation=14, zoom=1.0))
    out.append(p)

    opened = A.build(lid_deg=P.LID_OPEN_DEG, pawl_deg=P.PAWL_RELEASE_DEG, horn_deg=P.HORN_RELEASE_DEG)
    sc, _ = scene(opened)
    p = img / "hero_open.png"
    shot(p, sc, R.Camera(azimuth=32, elevation=28, zoom=1.0))
    out.append(p)

    # longitudinal section through the centre plane, seen from the right side
    keep = g.box(-200, 200, 0.0, 200, -200, 200)
    nums = numbers(items)
    sc, anchors = scene(items, keep=keep)
    for k in ("mcu", "amp", "charger", "boost", "contacts", "inserts", "stack_screws", "servo_screws", "clamp_screws", "pawl_spring", "pawl_screw", "ring_pawl_pin", "ring_pawl_washers", "ring_pawl_screw", "ring_pawl_spring", "sleeve", "hinge_pin", "yoke_pin", "turf_screws"):
        anchors.pop(k, None)
    for k in list(anchors):
        x, y, z = anchors[k]
        anchors[k] = (x, 0.0, z)
    anchors["lid"] = (-20.0, 0, 45.0)
    anchors["bowl"] = (-25.0, 0, -42.0)
    anchors["stage"] = (20.0, 0, 27.0)
    anchors["chassis"] = (-24.0, 0, -27.5)
    anchors["band"] = (-48.0, 0, -1.5)
    anchors["cell"] = (P.CELL_AXIS[0], 0, P.CELL_AXIS[1])
    anchors["spring"] = (P.HINGE_X + 1, 0, P.HINGE_Z)
    anchors["grass_base"] = (P.X_TIP - 4.0, 0, (P.Z_SOLE + P.Z_RAIL) / 2)
    anchors["grass_top"] = (50.0, 0, P.Z_TURF - 0.5)
    anchors["reader"] = (B.BLUE_X0 + 30.0, 0, (P.Z_PCB_TOP + P.Z_PCB_BOT) / 2)
    anchors["harness"] = (22.0, 0, -38.0)
    anchors["base_screws"] = (B.base_screw_xy()[0][0], 0, P.Z_SOLE + 3.0)
    p = img / "section.png"
    shot(p, sc, R.Camera(azimuth=-90, elevation=0, zoom=1.0), anchors, nums)
    out.append(p)
    return out


def render_exploded(img: Path) -> list[Path]:
    items = A.build()
    nums = numbers(items)
    lift = {it.key: it.explode for it in items}
    sc, anchors = scene(items, lift=lift)
    p = img / "exploded.png"
    shot(p, sc, R.Camera(azimuth=32, elevation=12, zoom=1.62), anchors, nums, size=(1900, 3600))
    return [p]


def render_steps(img: Path) -> list[Path]:
    out = []
    items = A.build()
    nums = numbers(items)
    opened = A.build(lid_deg=P.LID_OPEN_DEG, pawl_deg=P.PAWL_RELEASE_DEG, horn_deg=P.HORN_RELEASE_DEG)
    unlocked = A.build(lid_deg=P.LID_OPEN_DEG, pawl_deg=P.PAWL_RELEASE_DEG, horn_deg=P.HORN_RELEASE_DEG, locked=False)
    # the lid as it is slid onto the hinge: partly open, the two hinge pins waiting in their towers, the
    # forward leg of the spring not yet on its wire
    hinging = A.build(lid_deg=P.HINGE_MOUNT_DEG, pawl_deg=P.PAWL_RELEASE_DEG, horn_deg=P.HORN_RELEASE_DEG, hinge_parked=True, spring_seated=False)
    # the ring pawl as it is brought up onto its boss: turned so far that its finger stands behind the wall of the slot
    mounting = A.build(ring_pawl_deg=P.RPAWL_MOUNT_DEG, with_ring=False)
    pools = {"closed": items, "open": opened, "unlocked": unlocked, "hinging": hinging, "ring_mount": mounting}
    for st in STEPS:
        for view in st["views"]:
            out.append(render_step_view(img, pools[view.get("pose", "closed")], view, nums))
    return out


def render_step_view(img: Path, pool: list[A.Item], view: dict, nums: dict[str, int]) -> Path:
    """One picture of an assembly step.  ``keep`` (six extents of a box) shows only what lies inside that box,
    for a close view of one place."""
    keys = set(view["show"])
    new = [k for k in view.get("new", [])]
    lift = dict(view.get("lift", {}))
    keep = g.box(*view["keep"]) if "keep" in view else None
    sc, anchors = scene(pool, keys=keys | set(new), lift=lift, ghost=view.get("ghost", ()), keep=keep)
    cam = R.Camera(azimuth=view["az"], elevation=view["el"], zoom=view.get("zoom", 1.0))
    p = img / view["file"]
    labelled = view.get("label", new)
    shot(p, sc, cam, anchors, {k: nums[k] for k in labelled if k in nums})
    return p


def _zoomed(sc: R.Scene, p: Path, az: float, el: float, zoom: float, size=(1400, 1050)) -> None:
    R.render(sc, p, R.Camera(azimuth=az, elevation=el, zoom=zoom), size=size)


def _dashed(draw, p0, p1, fill, width: int = 4, dash: float = 16.0, gap: float = 11.0) -> None:
    n = math.dist(p0, p1)
    ux, uy = (p1[0] - p0[0]) / n, (p1[1] - p0[1]) / n
    s = 0.0
    while s < n:
        e = min(s + dash, n)
        draw.line([(p0[0] + ux * s, p0[1] + uy * s), (p0[0] + ux * e, p0[1] + uy * e)], fill=fill, width=width)
        s += dash + gap


def _plate(draw, xy, text: str, fill, font) -> None:
    """Text on a white plate, so that it stays readable over the parts."""
    x0, y0, x1, y1 = draw.textbbox(xy, text, font=font, anchor="lm")
    draw.rectangle([x0 - 8, y0 - 6, x1 + 8, y1 + 6], fill=(255, 255, 255), outline=fill, width=2)
    draw.text(xy, text, fill=fill, font=font, anchor="lm")


def render_latch_view(p: Path, title: str, sub: str, horn_deg: float, pose: dict, colour: tuple[int, int, int]) -> None:
    """The latch seen straight from above with the deck removed.

    The front of the ball is on the right and its left side (+Y) at the top.
    The direction of the servo arm is drawn against straight ahead, and the
    angle between the two is marked, so that the arm can be set by the picture.
    """
    from PIL import Image, ImageDraw

    w, h, head, foot = 1300, 1100, 150, 120
    reach = 24.0   # length of the two guide lines, mm
    dark = (40, 40, 40)
    it = A.by_key(A.build(**pose))
    sc = R.Scene()
    region = g.box(0, 44, -24, 24, P.SERVO_BASE_Z + 14, P.Z_DECK - P.DECK_T - 0.2)
    for key in ("servo", "horn", "pawl", "pawl_spring", "pawl_screw"):
        sc.add(it[key].bodies)
    sc.add(R.clip(it["stage"].bodies, region), opacity=0.35)
    sc.add(R.clip(it["lid"].bodies, g.box(30, 40, -6, 6, 14, P.Z_DECK - P.DECK_T - 0.2)))
    sc.add(R.clip(it["chassis"].bodies, g.box(0, 44, -24, 24, P.SERVO_BASE_Z + 10, 30)), opacity=0.5)
    z = P.SERVO_BASE_Z + P.SG90_ARM_Z1
    a = math.radians(horn_deg)
    anchors = {
        "c": (P.SERVO_X, P.SERVO_Y, z),
        "ahead": (P.SERVO_X + reach, P.SERVO_Y, z),
        "horn": (P.SERVO_X + reach * math.cos(a), P.SERVO_Y + reach * math.sin(a), z),
    }
    px = R.render(sc, p, R.Camera(azimuth=-90, elevation=90, zoom=1.25, up=(0.0, 1.0, 0.0)), size=(w, h), anchors=anchors)

    im = Image.new("RGB", (w, head + h + foot), (255, 255, 255))
    im.paste(Image.open(p).convert("RGB"), (0, head))
    d = ImageDraw.Draw(im)
    c, ahead, horn = ((x, y + head) for x, y in (px["c"], px["ahead"], px["horn"]))
    scale = math.dist(c, ahead) / reach   # pixels per mm

    _dashed(d, c, ahead, dark)
    d.line([c, horn], fill=colour, width=6)
    r = 19.0 * scale
    box = [c[0] - r, c[1] - r, c[0] + r, c[1] + r]
    # Pillow counts arc angles clockwise from "to the right"; the model counts them the other way
    if horn_deg < 0:
        d.arc(box, 0, -horn_deg, fill=colour, width=6)
    else:
        d.arc(box, 360 - horn_deg, 360, fill=colour, width=6)
    d.ellipse([c[0] - 8, c[1] - 8, c[0] + 8, c[1] + 8], fill=dark)
    mid = math.radians(-horn_deg / 2)
    rl = (reach + 1.5) * scale
    _plate(d, (c[0] + rl * math.cos(mid), c[1] + rl * math.sin(mid)), f"{abs(horn_deg):.0f}°", colour, R._font(46))
    side = -1 if horn_deg < 0 else 1   # the text goes on the side away from the arm
    _plate(d, (c[0] + 9.0 * scale, c[1] + side * 34), "straight ahead", dark, R._font(26))

    d.text((36, 18), title, fill=colour, font=R._font(78))
    d.text((40, 106), sub, fill=dark, font=R._font(30))
    y = head + h + 12
    d.text((36, y), "↑ left side of the ball: shaft end of the servo", fill=dark, font=R._font(28))
    d.text((36, y + 42), "↓ right side of the ball: the servo body runs this way", fill=dark, font=R._font(28))
    d.text((w - 36, y), "FRONT of the ball →", fill=dark, font=R._font(30), anchor="ra")
    d.text((w - 36, y + 42), "(speaker baffle, button)", fill=dark, font=R._font(28), anchor="ra")
    im.save(p)


def render_latch_views(img: Path) -> list[Path]:
    """The two pictures of the latch for the commissioning: arm at rest and at release."""
    out = []
    rest, rel = P.HORN_REST_DEG, P.HORN_RELEASE_DEG
    views = (
        ("latch_locked.png", "REST", f"lid latched: arm {abs(rest):.0f}° to the {HORN_REST_SIDE} of straight ahead", rest, dict(), (200, 60, 0)),
        ("latch_released.png", "RELEASE", f"lid opens: arm {abs(rel):.0f}° to the {HORN_RELEASE_SIDE} of straight ahead", rel, dict(pawl_deg=P.PAWL_RELEASE_DEG, horn_deg=rel), (0, 120, 60)),
    )
    for name, title, sub, deg, pose, colour in views:
        p = img / name
        render_latch_view(p, title, sub, deg, pose, colour)
        out.append(p)
    return out


def render_details(img: Path) -> list[Path]:
    out = render_latch_views(img)
    # --- emergency opening: section along the paper-clip path -----------------
    items = A.build()
    it = A.by_key(items)
    y0 = P.EMERGENCY_YZ[0]
    keep = g.box(18, 60, y0, 60, 4, 40)
    sc = R.Scene()
    for key in ("bezel", "lens", "cone", "led", "chassis", "stage", "lid", "pawl", "speaker", "spk_clamp", "band"):
        sc.add(R.clip(it[key].bodies, keep))
    start, direction = S.emergency_axis()
    clip_wire = cq.Solid.makeCylinder(0.55, 34.0, start - direction * 12.0, direction)
    sc.add([(clip_wire, "highlight")])
    p = img / "emergency.png"
    _zoomed(sc, p, -90, 0, 1.0)
    out.append(p)
    # --- the ring in its slot and the ring pawl, locked and released, seen from behind ---
    for name, locked in (("ring_locked.png", True), ("ring_released.png", False)):
        items = A.build(lid_deg=P.LID_OPEN_DEG, pawl_deg=P.PAWL_RELEASE_DEG, locked=locked)
        it = A.by_key(items)
        keep = g.box(-34, 20, -30, 36, 10, 60)
        sc = R.Scene()
        for key in ("stage", "ring", "ring_pawl"):
            sc.add(R.clip(it[key].bodies, keep), colour="chassis" if key == "stage" else None)
        p = img / name
        _zoomed(sc, p, 180, 58, 1.0)
        out.append(p)
    # --- the same from below: pawl, spring, washers and screw under the deck, and a section along the finger ---
    it = A.by_key(A.build())
    sc = R.Scene()
    for key in ("stage", "ring", "ring_pawl", "ring_pawl_pin", "ring_pawl_washers", "ring_pawl_screw", "ring_pawl_spring"):
        if key not in it:
            continue
        sc.add(R.clip(it[key].bodies, g.box(-34, 20, -30, 40, 10, 60)), colour="chassis" if key == "stage" else None)
    p = img / "ring_below.png"
    _zoomed(sc, p, 180, -70, 1.0)
    out.append(p)
    sc = R.Scene()
    for key in ("stage", "ring", "ring_pawl"):
        sc.add(R.clip(it[key].bodies, g.box(-34, 16, -60, 0.3, 10, 60)), colour="chassis" if key == "stage" else None)
    p = img / "ring_section.png"
    _zoomed(sc, p, 90, 5, 1.0)
    out.append(p)
    # --- hinge, closed and open ---------------------------------------------------
    for name, deg in (("hinge_closed.png", 0.0), ("hinge_open.png", P.LID_OPEN_DEG)):
        items = A.build(lid_deg=deg, pawl_deg=P.PAWL_RELEASE_DEG if deg else 0.0)
        it = A.by_key(items)
        keep = g.box(-75, -22, 0.0, 30, -12, 34)
        sc = R.Scene()
        for key in ("stage", "lid", "band", "bowl", "chassis", "hinge_pin", "sleeve", "spring", "yoke_pin", "charger", "boost"):
            sc.add(R.clip(it[key].bodies, keep))
        p = img / name
        _zoomed(sc, p, -90, 0, 1.0)
        out.append(p)
    # --- a Tonie on the grass ---------------------------------------------------
    items = A.build(with_tonie=True)
    sc, _ = scene(items)
    p = img / "grass.png"
    R.render(sc, p, R.Camera(azimuth=-30, elevation=24, zoom=1.0), size=(1400, 1050))
    out.append(p)
    keep = g.box(-60, 140, 0.0, 200, -60, 8.0)
    sc = R.Scene()
    for item in items:
        if item.key in ("lid", "stage", "ring", "ring_pawl", "ring_pawl_pin", "ring_pawl_washers", "ring_pawl_screw", "ring_pawl_spring", "pawl", "pawl_screw", "pawl_spring", "stack_screws", "spring", "sleeve", "hinge_pin", "yoke_pin"):
            continue
        sc.add(R.clip(item.bodies, keep))
    p = img / "grass_section.png"
    _zoomed(sc, p, -90, 0, 1.0)
    out.append(p)
    return out


def render_print_plate(img: Path) -> list[Path]:
    """All printed parts in print orientation, laid out on a virtual bed."""
    colours = {"bowl": "white", "band": "black", "lid": "red", "bezel": "black", "lens": "clear", "cone": "white", "stage": "stage", "chassis": "chassis", "pawl": "pawl", "pawl_cap": "pawl", "ring_pawl": "slider", "sleeve": "sleeve", "spk_clamp": "clamp", "grass_base": "grass", "grass_top": "grass"}
    layout = {
        "bowl": (-110, 60), "lid": (0, 60), "stage": (110, 60), "chassis": (-110, -55), "band": (0, -55), "ring_pawl": (93, -27),
        "spk_clamp": (95, -75), "bezel": (150, -35), "lens": (150, -75), "cone": (150, -105), "pawl": (95, -110), "pawl_cap": (77, -112), "sleeve": (60, -110),
        "grass_base": (-85, -185), "grass_top": (90, -185),
    }
    sc = R.Scene()
    bed = g.box(-175, 180, -240, 120, -1.0, -0.2)
    sc.add([(bed, "ghost")], opacity=0.5, edges=True)
    for key, (x, y) in layout.items():
        sc.add([(g.move(A.print_oriented(key), x, y, 0), colours[key])])
    p = img / "print_orientation.png"
    R.render(sc, p, R.Camera(azimuth=-60, elevation=38, zoom=1.0), size=(1800, 1400))
    return [p]


# --------------------------------------------------------------------------
def build_manual(root: Path) -> list[Path]:
    docs = root / "docs"
    img = docs / "img"
    img.mkdir(parents=True, exist_ok=True)
    files: list[Path] = []
    files += render_overview(img)
    files += render_exploded(img)
    files += render_steps(img)
    files += render_details(img)
    files += render_print_plate(img)
    items = A.build()
    nums = numbers(items)
    md = manual_markdown(items, nums, A.printed_parts())
    p = docs / "building_manual.md"
    p.write_text(md, encoding="utf-8")
    files.append(p)
    return files
