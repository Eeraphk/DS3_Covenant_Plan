"""Brightness variants, destination identity and advisory-only display metadata."""

from contextlib import nullcontext
import ctypes
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import cv2 as cv
import numpy as np

import display_mode
import environment_check as env
from farm_evidence import EvidenceReader, readable_other_row
from material_routes import active_hands
from replay_route import loot_rows
from travel_route import menu_reference, menu_matches, highlight_y, BONFIRE_HIGHLIGHTS
from tests.test_travel_retry import menu


def exposures(frame):
    for scale, offset in ((1, 0), (1, 18), (.8, 0), (1.25, 0), (.7, 24)):
        yield cv.convertScaleAbs(frame, alpha=scale, beta=offset)


class ContrastTests(unittest.TestCase):
    def test_active_and_inactive_durability_stripes(self):
        f = np.full((1080, 1920, 3), 5, np.uint8)
        f[908:912, 113:202] = (4, 5, 12)
        f[908:912, 359:448] = (2, 2, 49)
        for image in exposures(f):
            self.assertEqual(active_hands(image), (False, True))
        f[908:912, 113:202] = (0, 0, 47)
        for image in exposures(f):
            self.assertEqual(active_hands(image), (True, True))

    def test_red_wall_and_short_glints_do_not_act_as_a_weapon(self):
        f = np.zeros((1080, 1920, 3), np.uint8)
        f[900:920, 113:202] = (0, 0, 112)
        f[908:912, 359:378] = (0, 0, 50)
        for image in exposures(f):
            self.assertEqual(active_hands(image), (False, False))

    def test_pickup_requires_dark_panel_and_contrasting_letters(self):
        p = np.full((570, 720), 6, np.uint8)
        p[521:538, 158:170] = 175
        p[403:417, 165:177] = 200
        for image in exposures(p):
            self.assertEqual(loot_rows(image), 2)
        p[500:569, 388:610] = 118
        self.assertEqual(loot_rows(p), 0)
        self.assertEqual(loot_rows(np.full_like(p, 27)), 0)
        self.assertEqual(loot_rows(np.full_like(p, 160)), 0)

    def reader(self):
        reader = EvidenceReader.__new__(EvidenceReader)
        reader.cv = cv
        reader.np = np
        model = np.full((24, 16), 255, dtype=np.uint8)
        reader.quantities = {"1": [reader.pad_digit(model, 2)]}
        return reader

    def test_dark_narrow_amount_keeps_its_slot_in_the_stack(self):
        r = self.reader()
        im = np.full((36, 62, 3), 23, np.uint8)
        im[10:25, 29] = 200
        im[10:25, 30] = 147
        name = np.zeros((37, 313, 3), np.uint8)
        name[8:23, 17:24] = 148
        self.assertEqual(r.read_number(im), 1)
        self.assertTrue(readable_other_row(name, im, cv, np))
        self.assertFalse(readable_other_row(name, np.zeros_like(im), cv, np))

    def test_no_guess_for_faint_or_ambiguous_digits(self):
        r = self.reader()
        im = np.zeros((36, 62, 3), np.uint8)
        im[10:25, 29:31] = 65
        self.assertIsNone(r.read_number(im))
        im[10:25, 29:31] = 130
        r.quantities["7"] = r.quantities["1"]
        self.assertIsNone(r.read_number(im))
        self.assertIsNone(r.read_number(np.full_like(im, 255)))

    def test_two_clear_digits_stay_two_digits(self):
        r = self.reader()
        im = np.full((36, 62, 3), 4, np.uint8)
        im[10:25, 19:21] = 175
        im[10:25, 31:33] = 175
        for image in exposures(im):
            self.assertEqual(r.read_number(image), 11)

    def test_dark_menu_must_still_identify_both_name_and_preview(self):
        vision = SimpleNamespace(cv=cv, np=np)
        target = menu_reference(menu("Bonfire A"), bonfire=False, vision=vision)
        for image in exposures(menu("Bonfire A", y=633)):
            self.assertTrue(menu_matches(target, image, vision))
        for wrong in (menu("Bonfire B"), menu("Bonfire A", preview=1150)):
            for image in exposures(wrong):
                self.assertFalse(menu_matches(target, image, vision))

    def test_dim_highlight_needs_more_than_isolated_orange_pixels(self):
        f = np.zeros((1080, 1920, 3), np.uint8)
        box = BONFIRE_HIGHLIGHTS[1]
        f[234:235, 200:400] = (9, 39, 86)
        self.assertIsNone(highlight_y(f, box, np))
        f[235:239, 200:400] = (9, 39, 86)
        self.assertEqual(highlight_y(f, box, np), 236)
        f[234:239, 200:400] = (65, 71, 86)
        self.assertIsNone(highlight_y(f, box, np))


class Displays:
    """Fake a primary SDR screen and a second HDR screen."""

    def __init__(self, names=("left", "right")):
        self.names = names

    def GetDisplayConfigBufferSizes(self, flags, paths, modes):
        paths._obj.value = 2
        modes._obj.value = 4
        return 0

    def QueryDisplayConfig(self, flags, count, paths, modes, buffers, topology):
        for i in range(2):
            paths[i][2], paths[i][7] = i, 8 + i
        return 0

    def DisplayConfigGetDeviceInfo(self, ptr):
        buf = ptr._obj
        if buf[0] == display_mode.SOURCE_NAME:
            name = ctypes.create_unicode_buffer(self.names[buf[4]])
            ctypes.memmove(ctypes.addressof(buf) + 20, name, ctypes.sizeof(name))
        else:
            # The user's HDR preference alone must not be treated as active.
            buf[5] = 32
            buf[8] = 2 if buf[4] == 9 else 0
        return 0


class DisplayHintTests(unittest.TestCase):
    def test_mode_is_selected_by_monitor_and_active_mode(self):
        self.assertEqual(display_mode.display_modes(Displays(), "left"), "SDR")
        self.assertEqual(display_mode.display_modes(Displays(), "right"), "HDR")
        self.assertIsNone(display_mode.display_modes(Displays(), "unknown"))
        self.assertIsNone(display_mode.display_modes(Displays(("same", "same")), "same"))

    def test_topology_change_is_not_a_failure(self):
        user = Displays()
        user.QueryDisplayConfig = Mock(return_value=122)
        self.assertIsNone(display_mode.display_modes(user, "left"))

    def test_hdr_and_unsupported_api_do_not_block_equipment_checks(self):
        info = SimpleNamespace(width=1920, height=1080, dpi=96, hwnd=1)
        for mode in ("HDR", "SDR", None, OSError("query failed")):
            mock_mode = Mock(side_effect=mode) if isinstance(mode, Exception) else Mock(return_value=mode)
            with (self.subTest(mode=mode), patch("display_mode.game_display_mode", mock_mode),
                  patch.object(env, "RouteWindows") as windows, patch.object(env, "Game") as game,
                  patch.object(env, "load_calibrated_vision"), patch.object(env, "field_issue", return_value=""),
                  patch.object(env, "load_targets", return_value=({}, {})), patch.object(env, "scan_loadout") as scan,
                  patch.object(env, "open_game_screen", return_value=nullcontext((Mock(), "test")))):
                windows.return_value.current.return_value = info
                rows = env.inspect_environment({}, None, Mock(), Mock(), Mock())
                hint = next(row for row in rows if row["name"] == "亮度适配")
                self.assertEqual(hint["tone"], "success")
                if isinstance(mode, str):
                    self.assertIn(mode, hint["detail"])
                scan.assert_called_once()
                game.return_value.release.assert_called_once()
