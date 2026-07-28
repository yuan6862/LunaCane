import tempfile
import unittest

from data_collection import data_server_labeled as collector


def payload(batch_seq=0):
    return {
        "device_id": "test-device",
        "session_id": "test-session",
        "batch_seq": batch_seq,
        "samples": [{"t": 20, "ax": 1, "ay": 2, "az": 3, "gx": 4, "gy": 5, "gz": 6}],
    }


class DataCollectorTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        collector.configure_session("walk", "p01", "cane_body", "", self.tmpdir.name)
        collector.init_csv()
        collector._seen_batches.clear()
        self.client = collector.app.test_client()

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_invalid_sample_rejects_whole_batch(self):
        body = payload()
        body["samples"].append({"t": 40, "ax": "bad", "ay": 2, "az": 3, "gx": 4, "gy": 5, "gz": 6})
        response = self.client.post("/sensor", json=body)
        self.assertEqual(response.status_code, 400)
        with open(collector.CSV_FILE, encoding="utf-8") as handle:
            self.assertEqual(len(handle.readlines()), 1)

    def test_non_finite_sample_is_rejected(self):
        body = payload()
        body["samples"][0]["ax"] = "NaN"
        self.assertEqual(self.client.post("/sensor", json=body).status_code, 400)

    def test_duplicate_batch_is_acknowledged_but_not_written_twice(self):
        first = self.client.post("/sensor", json=payload())
        duplicate = self.client.post("/sensor", json=payload())
        self.assertEqual(first.json["received"], 1)
        self.assertTrue(duplicate.json["duplicate"])
        with open(collector.CSV_FILE, encoding="utf-8") as handle:
            self.assertEqual(len(handle.readlines()), 2)


if __name__ == "__main__":
    unittest.main()
