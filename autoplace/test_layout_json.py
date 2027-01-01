import unittest
from unittest.mock import Mock, patch

from layout_json import Cards, TRAPS, first_pass, plan_cards


class JsonPlacementTest(unittest.TestCase):
    def test_card_coverage(self):
        self.assertTrue(set(TRAPS).issubset(Cards().names))

    def test_groups(self):
        pending = [dict(type="mortar", tx=x, ty=0) for x in (0, 3, 6, 9)]
        slots = [(100, "mortar", 2), (250, "mortar", 1), (400, "mortar", 1)]
        batch = plan_cards(pending, slots)
        self.assertEqual([x for x, _ in batch], [400, 250, 100, 100])
        self.assertEqual([b for _, b in batch], pending)

    @patch("layout_json.batch_extras", return_value=([], []))
    @patch("main.quick_try", return_value=([], [], []))
    def test_traps_after_buildings(self, quick, batch):
        engine = Mock()
        engine.t.names = ["clan_castle"]
        castle = dict(type="clan_castle", tx=1, ty=2)
        traps = [dict(type=t, tx=i * 3, ty=10) for i, t in enumerate(TRAPS)]
        first_pass(engine, [castle] + traps, [(0, 0)], 19)
        quick.assert_called_once_with(engine, [castle], [(0, 0)], False)
        batch.assert_called_once_with(engine, traps)

    @patch("layout_json.batch_extras", return_value=([], []))
    def test_lower_hall(self, batch):
        engine = Mock()
        items = [dict(type="town_hall", tx=2, ty=2), dict(type="bomb", tx=8, ty=9)]
        first_pass(engine, items, [], 14)
        self.assertEqual([call.args[1] for call in batch.call_args_list], [[items[0]], [items[1]]])
