# This file is part of Tryton.  The COPYRIGHT file at the top level of
# this repository contains the full copyright notices and license terms.
import unittest
from unittest.mock import patch

import trytond.config  # noqa: F401 (imports status, avoids a cycle)
from trytond import status


class StatusTestCase(unittest.TestCase):
    "Test status"

    @patch.object(status, 'start_stat_thread', False)
    def test_processing_without_stat_thread_raises(self):
        "Test processing without stat thread propagates exceptions"
        with self.assertRaises(ValueError):
            with status.processing('test'):
                raise ValueError
