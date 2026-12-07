"""The scorer observes every terminal state after the same neutral time window."""
import unittest
from unittest.mock import patch

from pilot import marley


class CommitWindowTest(unittest.TestCase):
    def test_wait_precedes_only_native_read_for_success_and_failure(self):
        for score in (0, 1, None):
            order = []
            adapter = object.__new__(marley.Adapter)
            def read(operation):
                order.append(operation)
                return {"score":score,"provenance":{}}
            adapter._call = read
            with patch.object(marley.time, "sleep", side_effect=lambda n: order.append(n)), \
                    patch.object(marley.time, "monotonic", side_effect=[2.0,8.04]):
                result=adapter.score({})
            self.assertEqual(order,[6,"score"])
            self.assertEqual(result["score"],score)
            self.assertEqual(result["provenance"],{"score_revision":marley.SCORE_REVISION,
                "observation_delay_seconds":6,"observed_delay_seconds":6.04})
