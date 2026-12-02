---
name: python-tests
description: How to write unit tests for Python code in this workspace. Use when asked to add, write or fix tests.
---
# Writing Python tests

Use the standard library's unittest module. Don't add pytest or other packages.

## File and names
- Put the tests next to the code: tests for calculator/calc.py go in calculator/test_calc.py.
- One TestCase class per module, named after it: class TestCalc(unittest.TestCase).
- Name each test after the behaviour it checks: test_add_negative_numbers, not test_1.

## What to cover
For each function, write one test for each of:
1. A normal case.
2. Edge cases: empty input, zero, negative numbers, very large values.
3. Errors: use self.assertRaises for input the function should reject.

## Style
- Keep each test short: set up, call the function once, check the result.
- Use assertEqual, assertTrue, assertRaises; use assertAlmostEqual for floats.
- Give every test method a one-line docstring, like every other function here.

## Template
```python
import unittest

from calc import add


class TestCalc(unittest.TestCase):
    def test_add_two_numbers(self):
        """Adding two positive numbers returns their sum."""
        self.assertEqual(add(2, 3), 5)


if __name__ == "__main__":
    unittest.main()
```

## Running
You can't run Python with run_command. After writing the tests, tell the user to run them from the project folder with:
python3 -m unittest
