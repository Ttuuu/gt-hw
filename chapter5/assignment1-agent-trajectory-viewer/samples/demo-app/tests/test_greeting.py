import unittest

from src.greeting import greet


class GreetTests(unittest.TestCase):
    def test_uses_name(self) -> None:
        self.assertEqual(greet("Ada"), "Hello, Ada!")

    def test_blank_name_uses_world(self) -> None:
        self.assertEqual(greet("   "), "Hello, world!")


if __name__ == "__main__":
    unittest.main()
