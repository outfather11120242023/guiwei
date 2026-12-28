# -*- coding: utf-8 -*-
"""滚轮 / 扇形收纳盒样式：几何、渲染、状态机、设置与桌面集成回归测试（隔离临时目录，不触碰正式 data/）。"""

import math
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402

import box_styles as bs  # noqa: E402
from box_appearance import resolve_box_style  # noqa: E402
from settings_store import SettingsStore, default_settings, normalize_settings  # noqa: E402
import tests.test_desktop_smoke as smoke  # noqa: E402


def _spec(preset="xuanzhi"):
    s = default_settings()
    s["appearance"]["theme"] = preset
    s["appearance"]["box_color"]["preset"] = preset
    s = normalize_settings(s)
    return resolve_box_style(s, box={"id": "b1", "name": "测试", "color": "coral", "collapsed": False})


def _items(n):
    return [SimpleNamespace(id=f"it{i}", title=f"应用{i}", kind="app") for i in range(n)]


class BoxStyleGeometryTests(unittest.TestCase):
    def test_normalize_box_style(self):
        self.assertEqual(bs.normalize_box_style("Wheel"), "wheel")
        self.assertEqual(bs.normalize_box_style("fan"), "fan")
        self.assertEqual(bs.normalize_box_style("xx"), "normal")
        self.assertEqual(bs.normalize_box_style(None), "normal")

    def test_wheel_slots_center_largest_and_only_center_titled(self):
        slots = bs.compute_wheel_slots(0.0, 8)
        center = [s for s in slots if s["is_center"]]
        self.assertEqual(len(center), 1)
        self.assertEqual(center[0]["index"], 0)
        self.assertAlmostEqual(center[0]["icon_size"], 62.0, places=3)
        for s in slots:
            if not s["is_center"]:
                self.assertLess(s["icon_size"], 62.0)
                self.assertLess(s["opacity"], center[0]["opacity"])
                self.assertLessEqual(s["title_alpha"], 0.0)
        # 环绕：pos=0 时索引 7 位于上方相邻
        rels = {s["index"]: s["rel"] for s in slots}
        self.assertAlmostEqual(rels[7], -1.0)
        self.assertAlmostEqual(rels[1], 1.0)
        self.assertEqual(bs.compute_wheel_slots(0.0, 0), [])
        self.assertEqual(len(bs.compute_wheel_slots(0.0, 1)), 1)

    def test_wheel_state_damps_and_wraps(self):
        st = bs.WheelBoxState()
        st.step_delta(-1, 8)
        self.assertEqual(st.tgt_pos, 7.0)
        for _ in range(400):
            if not st.tick(0.016, 8):
                break
        self.assertFalse(st.animating)
        self.assertEqual(st.focused_index(8), 7)
        st.animate_to(2, 8)
        for _ in range(400):
            if not st.tick(0.016, 8):
                break
        self.assertEqual(st.focused_index(8), 2)

    def test_wheel_hit_test_center_slot_and_tick(self):
        h = bs.WHEEL_BOX_H
        body_h = h - bs.WHEEL_HEADER_H
        cx = bs.WHEEL_VIEW_X + bs.WHEEL_VIEW_W * 0.5
        hit = bs.wheel_hit_test(cx, bs.WHEEL_HEADER_H + body_h * 0.5, 3.0, 8)
        self.assertEqual(hit["zone"], "slot")
        self.assertEqual(hit["index"], 3)
        self.assertTrue(hit["is_center"])
        self.assertIsNone(bs.wheel_hit_test(cx, 10, 0.0, 8))
        tk = bs.compute_wheel_ticks(0.0, 8, viewport_h=body_h)[5]
        tx, ty, tw, th = tk["hit_rect"]
        hit2 = bs.wheel_hit_test(tx + tw * 0.5, bs.WHEEL_HEADER_H + ty + th * 0.5, 0.0, 8)
        self.assertEqual(hit2["zone"], "tick")
        self.assertEqual(hit2["index"], 5)

    def test_fan_seams_are_exactly_shared_for_any_heights(self):
        for k in range(bs.FAN_LEAF_COUNT):
            for frame in (0.0, 0.17, 0.5, 0.83, 1.0):
                edges = [frame if m in (k, k + 1) else 0.0 for m in range(bs.FAN_LEAF_COUNT + 1)]
                for left in range(bs.FAN_LEAF_COUNT - 1):
                    right = left + 1
                    pa = bs.build_seamless_sector_polygon(
                        bs.FAN_EDGE_DEGS[left], bs.FAN_EDGE_DEGS[left + 1], edges[left], edges[left + 1], segs=12)
                    pb = bs.build_seamless_sector_polygon(
                        bs.FAN_EDGE_DEGS[right], bs.FAN_EDGE_DEGS[right + 1], edges[right], edges[right + 1], segs=12)
                    # 外弧：左叶 s=1 末点 == 右叶 s=0 首点；内弧：左叶内弧首点(s=1) == 右叶内弧末点(s=0)
                    self.assertLessEqual(math.dist(pa[12], pb[0]), 1e-6)
                    self.assertLessEqual(math.dist(pa[13], pb[-1]), 1e-6)

    def test_fan_hit_test_leaves_and_transparent_outside(self):
        for k in range(bs.FAN_LEAF_COUNT):
            mid = bs.FAN_EDGE_DEGS[k] + bs.FAN_STEP_DEG * 0.5
            ix, iy = bs.fan_polar(bs.FAN_R_ICON, mid)
            hit = bs.fan_hit_test(ix, iy)
            self.assertEqual(hit, {"zone": "leaf_icon", "leaf_idx": k})
            ex, ey = bs.fan_polar(bs.FAN_R_OUT - 6.0, mid)
            self.assertEqual(bs.fan_hit_test(ex, ey)["zone"], "leaf_edge")
        self.assertIsNone(bs.fan_hit_test(3, 3))
        self.assertIsNone(bs.fan_hit_test(bs.FAN_BOX_W - 3, 3))
        self.assertIsNone(bs.fan_hit_test(bs.FAN_CX, bs.FAN_CY - 30))
        self.assertEqual(bs.fan_hit_test(10, 10, collapsed=True)["zone"], "collapsed")

    def test_fan_state_neighbors_rise_and_settle(self):
        st = bs.FanBoxState()
        st.set_hover_leaf(2)
        self.assertEqual(st.edges_tgt, [0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 0.0])
        for _ in range(400):
            if not st.tick(0.016):
                break
        self.assertAlmostEqual(st.edges_cur[2], 1.0)
        self.assertAlmostEqual(st.leaf_active_cur[2], 1.0)
        st.set_hover_leaf(-1)
        for _ in range(400):
            if not st.tick(0.016):
                break
        self.assertFalse(st.is_elevated())
        st.step_page(1, 8)
        self.assertEqual(st.visible_indices(8)[0], 1)
        self.assertEqual(st.visible_indices(3), [0, 1, 2, None, None, None])

    def test_fan_perimeter_closed_loop(self):
        pts = bs.sample_fan_perimeter(0, 0)
        self.assertGreater(len(pts), 40)
        self.assertLess(math.dist(pts[0], pts[-1]), 30.0)


class BoxStyleRenderTests(unittest.TestCase):
    def test_wheel_body_render_all_presets(self):
        for preset in ("xuanzhi", "liquid_glass", "celadon", "ink_mist"):
            sp = _spec(preset)
            img = bs.render_wheel_body_pil(None, _items(8), 0.0, bs.WHEEL_BOX_W, 278, sp, scale=1.25)
            self.assertEqual(img.size, (round(bs.WHEEL_BOX_W * 1.25), round(278 * 1.25)))
            a = img.getchannel("A")
            self.assertGreater(a.getpixel((img.width // 2 - 40, img.height // 2)), 0)
            self.assertEqual(a.getpixel((1, 1)), 0)
            empty = bs.render_wheel_body_pil(None, [], 0.0, bs.WHEEL_BOX_W, 82, sp)
            self.assertEqual(empty.size, (bs.WHEEL_BOX_W, 82))

    def test_fan_render_rest_hover_empty_collapsed_and_premul(self):
        sp = _spec("xuanzhi")
        box = {"id": "b1", "name": "常用应用", "collapsed": False, "index_num": 1}
        st = bs.FanBoxState()
        rest = bs.render_fan_box_pil(None, box, _items(8), st, sp)
        self.assertEqual(rest.size, (bs.FAN_BOX_W, bs.FAN_BOX_H))
        self.assertEqual(rest.getchannel("A").getpixel((2, 2)), 0)
        self.assertEqual(rest.getchannel("A").getpixel((bs.FAN_BOX_W - 3, 3)), 0)
        st.set_hover_leaf(3)
        for _ in range(60):
            st.tick(0.016)
        t0 = time.perf_counter()
        lifted = bs.render_fan_box_pil(None, box, _items(8), st, sp)
        self.assertLess(time.perf_counter() - t0, 1.0)
        self.assertNotEqual(rest.tobytes(), lifted.tobytes())
        empty = bs.render_fan_box_pil(None, box, [], bs.FanBoxState(), _spec("liquid_glass"))
        self.assertEqual(empty.size, (bs.FAN_BOX_W, bs.FAN_BOX_H))
        col = bs.render_fan_box_pil(None, dict(box, collapsed=True), _items(4), bs.FanBoxState(), sp)
        self.assertEqual(col.size, (bs.FAN_COLLAPSED_W, bs.FAN_COLLAPSED_H))

        raw = bs.rgba_to_premul_bgra(lifted)
        self.assertEqual(len(raw), lifted.width * lifted.height * 4)
        for i in range(0, len(raw), 4 * 997):
            b, g, r, a = raw[i], raw[i + 1], raw[i + 2], raw[i + 3]
            self.assertTrue(b <= a and g <= a and r <= a)


class BoxStyleSettingsTests(unittest.TestCase):
    def test_settings_box_style_default_valid_invalid_and_persist(self):
        self.assertEqual(default_settings()["interaction"]["box_style"], "normal")
        self.assertEqual(normalize_settings({})["interaction"]["box_style"], "normal")
        self.assertEqual(normalize_settings({"interaction": {"box_style": "fan"}})["interaction"]["box_style"], "fan")
        self.assertEqual(normalize_settings({"interaction": {"box_style": "round"}})["interaction"]["box_style"], "normal")
        with tempfile.TemporaryDirectory() as td:
            store = SettingsStore(Path(td))
            cfg = store.load()
            cfg["interaction"]["box_style"] = "wheel"
            store.save(cfg)
            self.assertEqual(store.load()["interaction"]["box_style"], "wheel")

    def test_starry_interaction_page_box_style_segment(self):
        from starry_settings import StarrySettingsDialog
        from tests.test_starry_settings import _StubApp

        with tempfile.TemporaryDirectory() as td:
            app = _StubApp(Path(td))
            dlg = StarrySettingsDialog(app, initial_section="interaction", headless=True, prefer_gpu=False)
            try:
                dlg.model.nav_ring_anim_start = -10.0
                dlg.model.page_fade_start = -10.0
                dlg.renderer.compose_stage(105.0, expand_p=1.0, collapse_p=0.0)
                hits = {hid: (box, meta) for hid, box, meta in dlg.renderer.hitboxes}
                for opt in ("normal", "wheel", "fan"):
                    self.assertIn(f"s:int.box_style:{opt}", hits)
                fbox, fmeta = hits["s:int.box_style:fan"]
                self.assertLess(fbox[2], 944.0)
                self.assertLess(fbox[3], hits["sl:int.snap"][0][1])
                dlg._on_click("s:int.box_style:fan", fmeta, (fbox[0] + fbox[2]) * 0.5)
                self.assertIn("扇形收纳盒", dlg.model.status_text)
                dlg._on_click("btn:save", {}, 800.0)
                self.assertEqual(app.settings["interaction"]["box_style"], "fan")
                self.assertEqual(app.store.load()["interaction"]["box_style"], "fan")
            finally:
                try:
                    dlg._close()
                except Exception:
                    pass


class BoxStyleDesktopTests(unittest.TestCase):
    setUpClass = classmethod(lambda cls: smoke.DesktopSmoke.setUpClass.__func__(cls))
    tearDownClass = classmethod(lambda cls: smoke.DesktopSmoke.tearDownClass.__func__(cls))

    def setUp(self):
        smoke.DesktopSmoke.setUp(self)

    def tearDown(self):
        smoke.DesktopSmoke.tearDown(self)

    def ev(self, x, y, delta=0):
        return SimpleNamespace(x=x, y=y, x_root=int(x), y_root=int(y), delta=delta)

    def _set_style(self, style):
        s = normalize_settings(self.app.settings)
        s["interaction"]["box_style"] = style
        self.app.apply_settings(s, persist=False, notify=False)
        self.root.update_idletasks()

    def _first_box_with_items(self, n=2):
        return next(b for b in self.app.core.state["boxes"] if len(b["items"]) >= n)

    def _assert_layout_ok(self):
        smoke.DesktopSmoke._assert_all_panels_valid_and_disjoint(self, self.app)

    def test_wheel_style_layout_scroll_and_click_open(self):
        app = self.app
        opened = []
        app.open_item = lambda iid: opened.append(iid)
        self._set_style("wheel")
        box = self._first_box_with_items(2)
        bid = box["id"]
        bx, by, bw, bh = app.panel_rects[bid]
        self.assertEqual(bw, bs.WHEEL_BOX_W)
        self.assertEqual(bh, bs.WHEEL_BOX_H)
        self.assertIn(bid, app._wheel_canvas_items)
        self._assert_layout_ok()

        n = len([i for i in box["items"] if i in app.core.by_id])
        cx = bx + bs.WHEEL_VIEW_X + bs.WHEEL_VIEW_W * 0.5
        cy = by + desktop_header() + (bh - desktop_header()) * 0.5
        app._on_wheel(self.ev(cx, cy, delta=-120))
        wst = app._wheel_states[bid]
        self.assertEqual(wst.tgt_pos, 1.0 % n)
        for _ in range(400):
            if not wst.tick(0.016, n):
                break
        app._refresh_wheel_box_visual(bid)
        self.assertEqual(wst.focused_index(n), 1 % n)

        app._on_press(self.ev(cx, cy))
        app._on_release(self.ev(cx, cy))
        items = [i for i in box["items"] if i in app.core.by_id]
        self.assertEqual(opened, [items[1 % n]])

        self._set_style("normal")
        self.assertNotEqual(app.panel_rects[bid][2], bs.WHEEL_BOX_W)
        self.assertEqual(app._wheel_canvas_items, {})

    def test_fan_style_hover_lift_click_open_fold_and_outside_passthrough(self):
        app = self.app
        opened = []
        app.open_item = lambda iid: opened.append(iid)
        self._set_style("fan")
        box = self._first_box_with_items(2)
        bid = box["id"]
        bx, by, bw, bh = app.panel_rects[bid]
        self.assertEqual((bw, bh), (bs.FAN_BOX_W, bs.FAN_BOX_H))
        self._assert_layout_ok()

        mid = bs.FAN_EDGE_DEGS[1] + bs.FAN_STEP_DEG * 0.5
        ix, iy = bs.fan_polar(bs.FAN_R_ICON, mid)
        app._on_cursor(self.ev(bx + ix, by + iy))
        fst = app._fan_states[bid]
        self.assertEqual(fst.hover_leaf, 1)
        self.assertFalse(app._box_tilt.is_tilted())
        for _ in range(60):
            fst.tick(0.016)
        app._refresh_fan_box_visual(bid)

        # 弧外空角不算命中盒子（桌面穿透）
        self.assertNotEqual(app._target_at(bx + 3, by + 3), bid)

        app._on_press(self.ev(bx + ix, by + iy))
        app._on_release(self.ev(bx + ix, by + iy))
        items = [i for i in box["items"] if i in app.core.by_id]
        self.assertEqual(opened, [items[1]])

        app.toggle_box(bid)
        self._drain()
        self.assertEqual(app.panel_rects[bid][2:], (bs.FAN_COLLAPSED_W, bs.FAN_COLLAPSED_H))
        cbx, cby, _, _ = app.panel_rects[bid]
        app._on_press(self.ev(cbx + 30, cby + 20))
        app._on_release(self.ev(cbx + 30, cby + 20))
        self._drain()
        self.assertEqual(app.panel_rects[bid][2:], (bs.FAN_BOX_W, bs.FAN_BOX_H))
        self._assert_layout_ok()

    def test_fan_box_drag_by_edge_moves_box(self):
        app = self.app
        self._set_style("fan")
        box = self._first_box_with_items(1)
        bid = box["id"]
        bx, by, _, _ = app.panel_rects[bid]
        mid = bs.FAN_EDGE_DEGS[0] + bs.FAN_STEP_DEG * 0.5
        ex, ey = bs.fan_polar(bs.FAN_R_OUT - 5.0, mid)
        sx, sy = bx + ex, by + ey
        app._on_press(self.ev(sx, sy))
        self.assertIsNotNone(app.box_candidate)
        app._on_motion(self.ev(sx + 40, sy + 30))
        self.assertEqual(app.moving_box, bid)
        app._on_release(self.ev(sx + 40, sy + 30))
        self._drain()
        self._assert_layout_ok()

    def _drain(self, timeout=1.5):
        deadline = time.monotonic() + timeout
        while app_anim(self.app) and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.01)
        self.root.update_idletasks()


def desktop_header():
    return smoke.desktop.HEADER_H


def app_anim(app):
    return app._motion_animator.is_animating()


if __name__ == "__main__":
    unittest.main()
