"""Offline replay of the receive-item popup following a single purchase."""
from contextlib import ExitStack
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flow import Halt, Session


INTENT = ("buy", 2, 3)
DISMISS = (1, 480, 514)
# The game can return a matching row underneath its loading overlay before
# showing the receipt. The last purchase can also leave an empty table.
ROW, LOADING, EMPTY, REWARD, CLOSED, AMBIGUOUS = range(6)


class ClockSession(Session):
    def __init__(self, folder):
        super().__init__({}, lambda line: None, folder=folder)
        self.sent.add(INTENT)
        self.elapsed = 0
        self.frames = []
        self.reads = []
        self.taps = []
        self.tap_times = []
        self.events = []
        self._on_event = self.events.append

    def pause(self, seconds):
        self.check()
        self.elapsed += max(seconds, 0)
        if self.elapsed > 60:
            raise AssertionError("settle exceeded the simulated deadline")

    def shot(self, screen):
        self.check()
        if screen != 1:
            raise AssertionError("unexpected capture outside buyer screen")
        frame = Image.new("RGB", (8, 8))
        frame.info["observation"] = self.frames[0]
        self.reads.append(self.frames[0])
        if len(self.frames) > 1:
            self.frames.pop(0)
        return frame

    def tap(self, screen, x, y, delay=.23):
        self.check()
        self.taps.append((screen, x, y))
        self.tap_times.append(self.elapsed)
        self.pause(delay)


class SettlementTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.bot = bot = ClockSession(Path(stack.enter_context(TemporaryDirectory())))
        stack.enter_context(patch.object(bot, "once", side_effect=AssertionError(
            "settle must not request a second confirmation")))
        stack.enter_context(patch("time.monotonic", side_effect=lambda: bot.elapsed))
        stack.enter_context(patch("seller.reward", side_effect=lambda im:
                                  im.info["observation"] in (REWARD, AMBIGUOUS)))
        stack.enter_context(patch("seller.listing_open", side_effect=lambda im:
                                  im.info["observation"] in (ROW, LOADING, EMPTY, AMBIGUOUS)))
        stack.enter_context(patch("seller.loading", side_effect=lambda im:
                                  im.info["observation"] == LOADING))
        stack.enter_context(patch("buyer.matches", side_effect=lambda im, stage, kind, qty:
                                  im.info["observation"] in (ROW, LOADING) and
                                  stage == "listing" and kind == 2 and qty == 5))

    def replay(self, *observations):
        self.bot.frames = list(observations)
        self.bot.settle(2, 3, 5)

    def assert_paid_once(self, next_row=True):
        b = self.bot
        self.assertEqual(b.sent, {INTENT})
        self.assertEqual(b.receipts, {(2, 3): 5})
        paid = [e for e in b.events if e["event"] == "paid"]
        self.assertEqual(len(paid), 1)
        self.assertEqual(tuple(paid[0][k] for k in ("kind", "ordinal", "reward_taps", "next_row")),
                         (2, 3, 1, next_row))
        self.assertEqual((paid[0]["proof"], paid[0]["price"], paid[0]["quantity"]),
                         ("item_received", 5000, 5))
        self.assertNotIn("before", paid[0])
        self.assertNotIn("after", paid[0])
        self.assertEqual(b.taps, [DISMISS])
        if next_row:
            self.assertEqual(b._paid_row, (2, b.elapsed, 5))
        else:
            self.assertIsNone(b._paid_row)

    def assert_unpaid(self, dismissals=0):
        b = self.bot
        self.assertEqual(b.sent, {INTENT})
        self.assertFalse(b.receipts)
        self.assertFalse([e for e in b.events if e["event"] in ("paid", "intent")])
        self.assertFalse(list(b.log.glob("paid-*.png")))
        self.assertEqual(b.taps, [DISMISS] * dismissals)
        self.assertIsNone(b._paid_row)

    def test_loading_and_matching_rows_before_reward_do_not_settle(self):
        frames = (LOADING, LOADING, ROW, ROW, REWARD, REWARD, ROW, ROW)
        self.replay(*frames)
        self.assertEqual(self.bot.reads, list(frames))
        self.assert_paid_once()

    def test_last_purchase_can_return_to_an_empty_table(self):
        self.replay(REWARD, EMPTY, EMPTY)
        self.assert_paid_once(next_row=False)

    def test_interrupted_return_needs_two_new_ready_frames(self):
        frames = (CLOSED, REWARD, ROW, CLOSED, ROW, LOADING, LOADING, ROW, ROW)
        self.replay(*frames)
        self.assertEqual(self.bot.reads, list(frames))
        self.assert_paid_once()

    def test_matching_rows_alone_are_not_a_receipt(self):
        with self.assertRaises(Halt):
            self.replay(ROW)
        self.assert_unpaid()

    def test_visible_table_cannot_be_dismissed_as_a_reward(self):
        with self.assertRaises(Halt):
            self.replay(AMBIGUOUS, ROW)
        self.assert_unpaid()

    def test_stuck_popup_dismissals_are_limited_and_spaced(self):
        with self.assertRaises(Halt):
            self.replay(REWARD)
        self.assert_unpaid(dismissals=4)
        times = self.bot.tap_times
        self.assertTrue(all(b - a >= .4 for a, b in zip(times, times[1:])))

    def test_isolated_ready_frame_after_reward_cannot_settle(self):
        with self.assertRaises(Halt):
            self.replay(REWARD, ROW, CLOSED)
        self.assert_unpaid(dismissals=1)

    def test_stop_during_settlement_never_resends(self):
        b = self.bot
        b.frames = [REWARD, ROW, ROW]
        original = b.pause
        def stop_after_dismissal(seconds):
            if b.taps:
                b.stop.set()
            original(seconds)
        with patch.object(b, "pause", side_effect=stop_after_dismissal), self.assertRaises(Halt):
            b.settle(2, 3, 5)
        self.assert_unpaid(dismissals=1)

    def test_duplicate_settlement_never_reconfirms_or_records_twice(self):
        self.replay(REWARD, ROW, ROW)
        self.assert_paid_once()
        b = self.bot
        previous = (list(b.events), list(b.reads), list(b.taps))
        with self.assertRaises(Halt):
            self.replay(REWARD, ROW, ROW)
        self.assertEqual((b.events, b.reads, b.taps), previous)
        self.assertEqual(b.receipts, {(2, 3): 5})


if __name__ == "__main__":
    unittest.main()
