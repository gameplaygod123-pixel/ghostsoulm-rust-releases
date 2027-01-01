"""Offline replay of buyer settlement after the single confirmation tap."""
from contextlib import ExitStack
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flow import Halt, Session


BEFORE, AFTER = 140778, 135778
INTENT = ("buy", 2, 3)
CLOSED, REWARD = object(), object()


class ClockSession(Session):
    def __init__(self, folder):
        super().__init__({}, lambda line: None, folder=folder)
        # once() has already sent the confirmation and waited 350 ms.
        self.sent.add(INTENT)
        self.elapsed = .35
        self.frames = []
        self.reads = []
        self.taps = []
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
        # First complete frame 730 ms after the original confirmation.
        self.elapsed = max(.73, self.elapsed)
        frame = Image.new("RGB", (8, 8))
        frame.info["observation"] = self.frames[0]
        if len(self.frames) > 1:
            self.frames.pop(0)
        return frame

    def read_gold(self, frame):
        amount = frame.info["observation"]
        self.reads.append((self.elapsed, amount))
        return amount

    def tap(self, screen, x, y, delay=.23):
        self.taps.append((screen, x, y))
        self.pause(delay)


class SettlementTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.bot = bot = ClockSession(Path(stack.enter_context(TemporaryDirectory())))
        stack.enter_context(patch.object(bot, "once", side_effect=AssertionError(
            "settle must not request a second confirmation")))
        stack.enter_context(patch("time.monotonic", side_effect=lambda: bot.elapsed))
        stack.enter_context(patch("flow.read_gold", side_effect=bot.read_gold))
        stack.enter_context(patch("seller.reward", side_effect=lambda im:
                                  im.info["observation"] is REWARD))
        stack.enter_context(patch("seller.listing_open", side_effect=lambda im:
                                  im.info["observation"] not in (REWARD, CLOSED)))

    def replay(self, *observations):
        self.bot.frames = list(observations)
        self.bot.settle(2, 3, BEFORE)

    def assert_paid_once(self):
        b = self.bot
        self.assertEqual(b.sent, {INTENT})
        self.assertEqual(b.receipts, {(2, 3)})
        paid = [e for e in b.events if e["event"] == "paid"]
        self.assertEqual(len(paid), 1)
        self.assertEqual(tuple(paid[0][k] for k in ("kind", "ordinal", "before", "after")),
                         (2, 3, BEFORE, AFTER))
        self.assertEqual([amount for _, amount in b.reads[-2:]], [AFTER, AFTER])
        self.assertNotIn((1, 545, 450), b.taps)

    def assert_unpaid(self):
        b = self.bot
        self.assertEqual(b.sent, {INTENT})
        self.assertFalse(b.receipts)
        self.assertFalse([e for e in b.events if e["event"] in ("paid", "intent")])
        self.assertFalse(list(b.log.glob("paid-*.png")))
        self.assertFalse(b.taps)

    def test_transient_wrong_balance_at_730ms_then_exact_debit(self):
        self.replay(130778, AFTER, AFTER)
        self.assertEqual(self.bot.reads[0], (.73, 130778))
        self.assert_paid_once()
        self.assertFalse(self.bot.taps)

    def test_interrupted_debit_needs_two_new_matching_reads(self):
        self.replay(BEFORE, AFTER, 135773, AFTER, AFTER)
        self.assertEqual([a for _, a in self.bot.reads[:5]],
                         [BEFORE, AFTER, 135773, AFTER, AFTER])
        self.assert_paid_once()
        self.assertFalse(self.bot.taps)

    def test_delayed_reward_and_unreadable_frames(self):
        self.replay(CLOSED, None, BEFORE, REWARD, REWARD, None, AFTER, None, AFTER, AFTER)
        self.assertEqual(self.bot.taps, [(1, 500, 166)])
        self.assert_paid_once()

    def test_stable_wrong_balance_is_not_a_receipt(self):
        with self.assertRaises(Halt):
            self.replay(BEFORE, 130778, 130778)
        self.assert_unpaid()

    def test_unchanged_balance_times_out_without_retry(self):
        with self.assertRaises(Halt):
            self.replay(BEFORE)
        self.assertGreaterEqual(self.bot.elapsed, 25)
        self.assert_unpaid()

    def test_isolated_exact_read_then_unreadable_is_not_a_receipt(self):
        with self.assertRaises(Halt):
            self.replay(BEFORE, AFTER, None)
        self.assert_unpaid()

    def test_duplicate_settlement_never_reconfirms_or_records_twice(self):
        self.replay(AFTER, AFTER)
        with self.assertRaises(Halt):
            self.replay(AFTER, AFTER)
        self.assert_paid_once()
        self.assertFalse(self.bot.taps)


if __name__ == "__main__":
    unittest.main()
