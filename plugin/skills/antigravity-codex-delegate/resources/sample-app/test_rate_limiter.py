import unittest

from rate_limiter import SlidingWindowRateLimiter


class SlidingWindowRateLimiterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = 10.0
        self.limiter = SlidingWindowRateLimiter(2, 5.0, clock=lambda: self.now)

    def test_allows_up_to_capacity(self) -> None:
        self.assertTrue(self.limiter.allow("a"))
        self.assertTrue(self.limiter.allow("a"))
        self.assertFalse(self.limiter.allow("a"))

    def test_remaining_tracks_capacity(self) -> None:
        self.assertEqual(self.limiter.remaining("a"), 2)
        self.limiter.allow("a")
        self.assertEqual(self.limiter.remaining("a"), 1)

    def test_keys_are_independent(self) -> None:
        self.limiter.allow("a")
        self.assertTrue(self.limiter.allow("b"))

    def test_old_requests_expire(self) -> None:
        self.limiter.allow("a")
        self.now += 6
        self.assertTrue(self.limiter.allow("a"))


if __name__ == "__main__":
    unittest.main()
