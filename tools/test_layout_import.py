import json
import tempfile
import unittest
from pathlib import Path

from coc_vision.layout_import import import_layout


class ImportTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "layout.json"
        self.data = dict(
            version=1,
            grid_size=44,
            town_hall_level=19,
            walls=[[43, 42]],
            buildings=[dict(type="town_hall", tx=1, ty=2)],
            traps=[dict(type="bomb", tx=20, ty=20)],
        )

    def test_coordinates(self):
        result = json.loads(import_layout("\ufeff" + json.dumps(self.data), self.path))
        self.assertEqual(result, dict(th=19, count=1, walls=1, traps=1))
        layout = json.loads(self.path.read_text("utf8"))
        self.assertEqual(layout["walls"], [[43, 42]])
        self.assertEqual(layout["buildings"][0]["tx"], 1)
        self.assertEqual(layout["buildings"][0]["ty"], 2)
        self.assertEqual(layout["traps"], self.data["traps"])

    def test_invalid(self):
        for change in [
            dict(walls=[[1, 2]]),
            dict(walls=[[0, 0]] * 2),
            dict(walls=[[44, 0]]),
            dict(walls=[[False, 0]]),
            dict(town_hall_level=20),
            dict(traps=[dict(type="bomb", tx=1, ty=2)]),
            dict(grid_size=45),
            dict(version=2),
            dict(buildings=[dict(type="unknown", tx=0, ty=0)]),
            dict(buildings=[], walls=[], traps=[]),
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                import_layout(json.dumps(self.data | change), self.path)
            self.assertFalse(self.path.exists())
