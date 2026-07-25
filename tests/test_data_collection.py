import csv
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from data_collection import data_server_debug


class DebugDataServerTests(unittest.TestCase):
    def test_reset_csv_starts_a_fresh_collection(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_file = Path(tmpdir) / "bmi_data_debug.csv"
            csv_file.write_text("old,data\n1,2\n", encoding="utf-8")

            with mock.patch.object(data_server_debug, "CSV_FILE", str(csv_file)), mock.patch(
                "builtins.print"
            ):
                data_server_debug.sample_count = 42
                data_server_debug.reset_csv()

            with csv_file.open(newline="", encoding="utf-8") as handle:
                rows = list(csv.reader(handle))

        self.assertEqual(rows, [data_server_debug.HEADER])
        self.assertEqual(data_server_debug.sample_count, 0)


if __name__ == "__main__":
    unittest.main()
