import tempfile
import unittest
from pathlib import Path
import app

class DatabaseTests(unittest.TestCase):
    def test_persistence(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"test.sqlite3"
            app.init_db(path)
            self.assertEqual(app.snapshot(path)["total"], 0)
            rid = app.add_record({"sector":"Память","title":"Тест","body":"Данные"},path)
            app.init_db(path)
            result=app.snapshot(path)
            self.assertEqual(result["total"],1)
            self.assertEqual(result["nodes"][0]["id"],rid)
            self.assertEqual(result["nodes"][0]["title"],"Тест")
            with self.assertRaises(ValueError):
                app.add_record({"sector":"invalid","title":"Test"},path)

if __name__ == "__main__":
    unittest.main()
