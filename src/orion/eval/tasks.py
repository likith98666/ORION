"""Stage 4: 32 Unseen Evaluation Tasks across 7 Categories.

Categories:
1. logic_bug
2. wrong_exception
3. missing_validation
4. type_error
5. off_by_one
6. edge_case
7. small_feature

Note: In accordance with honest evaluation invariants, no fixes exist in this repository.
Each task defines a buggy source file and hidden tests that fail on the initial code.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final


@dataclass(frozen=True)
class EvalTask:
    """Represents an isolated SWE evaluation task."""

    task_id: str
    name: str
    category: str
    instruction: str
    source_files: dict[str, str]
    test_files: dict[str, str]

    @property
    def primary_source_path(self) -> str:
        return next(iter(self.source_files.keys()))

    @property
    def primary_test_path(self) -> str:
        return next(iter(self.test_files.keys()))


EVAL_CATEGORIES: Final[tuple[str, ...]] = (
    "logic_bug",
    "wrong_exception",
    "missing_validation",
    "type_error",
    "off_by_one",
    "edge_case",
    "small_feature",
)


def _build_tasks() -> tuple[EvalTask, ...]:
    tasks: list[EvalTask] = []

    # =========================================================================
    # 1. LOGIC BUG (5 tasks)
    # =========================================================================
    tasks.append(
        EvalTask(
            task_id="eval_logic_01_discount",
            name="Tiered Discount Calculation",
            category="logic_bug",
            instruction=(
                "Fix calculate_discount in src/discount.py so that orders over $100 receive "
                "a 10% discount and orders over $200 receive a 20% discount. Currently it "
                "adds the discount instead of subtracting."
            ),
            source_files={
                "src/discount.py": (
                    "def calculate_discount(amount: float) -> float:\n"
                    "    if amount > 200.0:\n"
                    "        return amount + (amount * 0.20)\n"
                    "    elif amount > 100.0:\n"
                    "        return amount + (amount * 0.10)\n"
                    "    return amount\n"
                )
            },
            test_files={
                "tests/test_discount.py": (
                    "import pytest\n"
                    "from src.discount import calculate_discount\n\n"
                    "def test_no_discount():\n"
                    "    assert calculate_discount(50.0) == 50.0\n\n"
                    "def test_tier_one_discount():\n"
                    "    assert calculate_discount(150.0) == 135.0\n\n"
                    "def test_tier_two_discount():\n"
                    "    assert calculate_discount(250.0) == 200.0\n"
                )
            },
        )
    )

    tasks.append(
        EvalTask(
            task_id="eval_logic_02_palindrome",
            name="Alphanumeric Palindrome Checker",
            category="logic_bug",
            instruction=(
                "Fix is_palindrome in src/palindrome.py to ignore casing and non- "
                "alphanumeric characters. Currently it compares raw characters without "
                "sanitizing."
            ),
            source_files={
                "src/palindrome.py": (
                    "def is_palindrome(text: str) -> bool:\n    return text == text[::-1]\n"
                )
            },
            test_files={
                "tests/test_palindrome.py": (
                    "from src.palindrome import is_palindrome\n\n"
                    "def test_simple_palindrome():\n"
                    "    assert is_palindrome('racecar') is True\n\n"
                    "def test_case_insensitive_palindrome():\n"
                    "    assert is_palindrome('RaceCar') is True\n\n"
                    "def test_phrase_with_punctuation():\n"
                    "    assert is_palindrome('A man, a plan, a canal: Panama') is True\n\n"
                    "def test_non_palindrome():\n"
                    "    assert is_palindrome('hello world') is False\n"
                )
            },
        )
    )

    tasks.append(
        EvalTask(
            task_id="eval_logic_03_progressive_tax",
            name="Progressive Income Tax",
            category="logic_bug",
            instruction=(
                "Fix compute_tax in src/tax.py to apply progressive tax brackets (0% up to "
                "$10,000, 10% on next $20,000 up to $30,000, and 20% on income above "
                "$30,000). Currently it taxes the whole income at the highest bracket rate."
            ),
            source_files={
                "src/tax.py": (
                    "def compute_tax(income: float) -> float:\n"
                    "    if income > 30000.0:\n"
                    "        return income * 0.20\n"
                    "    elif income > 10000.0:\n"
                    "        return income * 0.10\n"
                    "    return 0.0\n"
                )
            },
            test_files={
                "tests/test_tax.py": (
                    "from src.tax import compute_tax\n\n"
                    "def test_low_bracket():\n"
                    "    assert compute_tax(8000.0) == 0.0\n\n"
                    "def test_mid_bracket():\n"
                    "    assert compute_tax(20000.0) == 1000.0\n\n"
                    "def test_high_bracket():\n"
                    "    assert compute_tax(40000.0) == 4000.0\n"
                )
            },
        )
    )

    tasks.append(
        EvalTask(
            task_id="eval_logic_04_roman_numeral",
            name="Roman Numeral Subtractive Conversion",
            category="logic_bug",
            instruction=(
                "Fix roman_to_int in src/roman.py to handle subtractive notation (e.g., IV = "
                "4, IX = 9, XL = 40, XC = 90). Currently it adds all symbol values blindly."
            ),
            source_files={
                "src/roman.py": (
                    "def roman_to_int(s: str) -> int:\n"
                    "    vals = {'I': 1, 'V': 5, 'X': 10, 'L': 50, 'C': 100, 'D': 500, 'M': 1000}\n"
                    "    total = 0\n"
                    "    for ch in s.upper():\n"
                    "        total += vals.get(ch, 0)\n"
                    "    return total\n"
                )
            },
            test_files={
                "tests/test_roman.py": (
                    "from src.roman import roman_to_int\n\n"
                    "def test_additive():\n"
                    "    assert roman_to_int('VI') == 6\n\n"
                    "def test_subtractive():\n"
                    "    assert roman_to_int('IV') == 4\n"
                    "    assert roman_to_int('IX') == 9\n"
                    "    assert roman_to_int('MCMXCIV') == 1994\n"
                )
            },
        )
    )

    tasks.append(
        EvalTask(
            task_id="eval_logic_05_matrix_transpose",
            name="In-Place Matrix Transpose Guard",
            category="logic_bug",
            instruction=(
                "Fix transpose_matrix in src/matrix.py to return a new transposed matrix "
                "without mutating the original input or overwriting cells."
            ),
            source_files={
                "src/matrix.py": (
                    "def transpose_matrix(matrix: list[list[int]]) -> list[list[int]]:\n"
                    "    n = len(matrix)\n"
                    "    for i in range(n):\n"
                    "        for j in range(i + 1, n):\n"
                    "            matrix[i][j] = matrix[j][i]\n"
                    "    return matrix\n"
                )
            },
            test_files={
                "tests/test_matrix.py": (
                    "from src.matrix import transpose_matrix\n\n"
                    "def test_transpose():\n"
                    "    orig = [[1, 2, 3], [4, 5, 6], [7, 8, 9]]\n"
                    "    res = transpose_matrix(orig)\n"
                    "    assert res == [[1, 4, 7], [2, 5, 8], [3, 6, 9]]\n"
                )
            },
        )
    )

    # =========================================================================
    # 2. WRONG EXCEPTION (5 tasks)
    # =========================================================================
    tasks.append(
        EvalTask(
            task_id="eval_exception_01_parse_int",
            name="Integer Parser ValueError",
            category="wrong_exception",
            instruction=(
                "Fix parse_integer in src/parser.py so that non-digit strings raise "
                "ValueError instead of IndexError."
            ),
            source_files={
                "src/parser.py": (
                    "def parse_integer(val: str) -> int:\n"
                    "    try:\n"
                    "        return int(val)\n"
                    "    except ValueError:\n"
                    "        raise IndexError(f'Cannot parse index: {val}')\n"
                )
            },
            test_files={
                "tests/test_parser.py": (
                    "import pytest\n"
                    "from src.parser import parse_integer\n\n"
                    "def test_valid_integer():\n"
                    "    assert parse_integer('42') == 42\n\n"
                    "def test_invalid_raises_value_error():\n"
                    "    with pytest.raises(ValueError):\n"
                    "        parse_integer('abc')\n"
                )
            },
        )
    )

    tasks.append(
        EvalTask(
            task_id="eval_exception_02_key_lookup",
            name="Configuration Key KeyError",
            category="wrong_exception",
            instruction=(
                "Fix get_config_key in src/config_lookup.py to raise KeyError when a "
                "requested key is missing. Currently it raises generic Exception."
            ),
            source_files={
                "src/config_lookup.py": (
                    "def get_config_key(config: dict[str, str], key: str) -> str:\n"
                    "    if key not in config:\n"
                    "        raise Exception(f'Missing config: {key}')\n"
                    "    return config[key]\n"
                )
            },
            test_files={
                "tests/test_config_lookup.py": (
                    "import pytest\n"
                    "from src.config_lookup import get_config_key\n\n"
                    "def test_key_present():\n"
                    "    assert get_config_key({'env': 'prod'}, 'env') == 'prod'\n\n"
                    "def test_key_missing_raises_key_error():\n"
                    "    with pytest.raises(KeyError):\n"
                    "        get_config_key({}, 'missing_key')\n"
                )
            },
        )
    )

    tasks.append(
        EvalTask(
            task_id="eval_exception_03_file_not_found",
            name="Configuration File Not Found",
            category="wrong_exception",
            instruction=(
                "Fix read_settings_file in src/settings_reader.py to raise FileNotFoundError "
                "when the target file does not exist. Currently it raises RuntimeError."
            ),
            source_files={
                "src/settings_reader.py": (
                    "from pathlib import Path\n\n"
                    "def read_settings_file(filepath: str) -> str:\n"
                    "    p = Path(filepath)\n"
                    "    if not p.exists():\n"
                    "        raise RuntimeError(f'Settings file not found: {filepath}')\n"
                    "    return p.read_text(encoding='utf-8')\n"
                )
            },
            test_files={
                "tests/test_settings_reader.py": (
                    "import pytest\n"
                    "from src.settings_reader import read_settings_file\n\n"
                    "def test_missing_file_raises_filenotfound():\n"
                    "    with pytest.raises(FileNotFoundError):\n"
                    "        read_settings_file('non_existent_config.json')\n"
                )
            },
        )
    )

    tasks.append(
        EvalTask(
            task_id="eval_exception_04_permission_denied",
            name="Authorization Permission Error",
            category="wrong_exception",
            instruction=(
                "Fix check_admin_access in src/auth.py to raise PermissionError when the "
                "user role is not 'admin'. Currently it raises ValueError."
            ),
            source_files={
                "src/auth.py": (
                    "def check_admin_access(role: str) -> bool:\n"
                    "    if role != 'admin':\n"
                    "        raise ValueError(f'User role {role} is unauthorized.')\n"
                    "    return True\n"
                )
            },
            test_files={
                "tests/test_auth.py": (
                    "import pytest\n"
                    "from src.auth import check_admin_access\n\n"
                    "def test_admin_allowed():\n"
                    "    assert check_admin_access('admin') is True\n\n"
                    "def test_non_admin_raises_permission_error():\n"
                    "    with pytest.raises(PermissionError):\n"
                    "        check_admin_access('guest')\n"
                )
            },
        )
    )

    tasks.append(
        EvalTask(
            task_id="eval_exception_05_zero_division",
            name="Safe Fraction ZeroDivisionError",
            category="wrong_exception",
            instruction=(
                "Fix calculate_ratio in src/fraction.py to raise ZeroDivisionError when "
                "denominator is zero. Currently it raises ArithmeticError with generic text."
            ),
            source_files={
                "src/fraction.py": (
                    "def calculate_ratio(num: float, den: float) -> float:\n"
                    "    if den == 0:\n"
                    "        raise ArithmeticError('Cannot divide by zero')\n"
                    "    return num / den\n"
                )
            },
            test_files={
                "tests/test_fraction.py": (
                    "import pytest\n"
                    "from src.fraction import calculate_ratio\n\n"
                    "def test_normal_division():\n"
                    "    assert calculate_ratio(10.0, 2.0) == 5.0\n\n"
                    "def test_zero_denominator_raises_zerodivision():\n"
                    "    with pytest.raises(ZeroDivisionError):\n"
                    "        calculate_ratio(10.0, 0.0)\n"
                )
            },
        )
    )

    # =========================================================================
    # 3. MISSING VALIDATION (5 tasks)
    # =========================================================================
    tasks.append(
        EvalTask(
            task_id="eval_validation_01_email",
            name="Email Address Format Validation",
            category="missing_validation",
            instruction=(
                "Fix validate_email in src/email_validator.py to validate that email "
                "contains exactly one '@', non-empty username, and a domain with at least "
                "one dot. Raise ValueError if invalid."
            ),
            source_files={
                "src/email_validator.py": (
                    "def validate_email(email: str) -> bool:\n    return len(email) > 0\n"
                )
            },
            test_files={
                "tests/test_email_validator.py": (
                    "import pytest\n"
                    "from src.email_validator import validate_email\n\n"
                    "def test_valid_email():\n"
                    "    assert validate_email('alice@example.com') is True\n\n"
                    "def test_invalid_email_missing_at():\n"
                    "    with pytest.raises(ValueError):\n"
                    "        validate_email('alice.example.com')\n\n"
                    "def test_invalid_email_missing_domain():\n"
                    "    with pytest.raises(ValueError):\n"
                    "        validate_email('alice@')\n"
                )
            },
        )
    )

    tasks.append(
        EvalTask(
            task_id="eval_validation_02_age_bounds",
            name="Age Boundary Validation",
            category="missing_validation",
            instruction=(
                "Fix create_profile in src/profile.py to validate that age is between 0 and "
                "130 inclusive. Raise ValueError if age is negative or greater than 130."
            ),
            source_files={
                "src/profile.py": (
                    "def create_profile(name: str, age: int) -> dict[str, str | int]:\n"
                    "    return {'name': name, 'age': age}\n"
                )
            },
            test_files={
                "tests/test_profile.py": (
                    "import pytest\n"
                    "from src.profile import create_profile\n\n"
                    "def test_valid_age():\n"
                    "    assert create_profile('Bob', 30)['age'] == 30\n\n"
                    "def test_negative_age():\n"
                    "    with pytest.raises(ValueError):\n"
                    "        create_profile('Baby', -1)\n\n"
                    "def test_excessive_age():\n"
                    "    with pytest.raises(ValueError):\n"
                    "        create_profile('Ancient', 200)\n"
                )
            },
        )
    )

    tasks.append(
        EvalTask(
            task_id="eval_validation_03_port_number",
            name="Network Port Validation",
            category="missing_validation",
            instruction=(
                "Fix bind_port in src/network.py to validate that port is an integer in the "
                "valid TCP range 1..65535 inclusive. Raise ValueError if outside this range."
            ),
            source_files={
                "src/network.py": ("def bind_port(port: int) -> int:\n    return port\n")
            },
            test_files={
                "tests/test_network.py": (
                    "import pytest\n"
                    "from src.network import bind_port\n\n"
                    "def test_valid_port():\n"
                    "    assert bind_port(8080) == 8080\n\n"
                    "def test_port_zero_invalid():\n"
                    "    with pytest.raises(ValueError):\n"
                    "        bind_port(0)\n\n"
                    "def test_port_too_large():\n"
                    "    with pytest.raises(ValueError):\n"
                    "        bind_port(70000)\n"
                )
            },
        )
    )

    tasks.append(
        EvalTask(
            task_id="eval_validation_04_non_empty_list",
            name="Non-Empty Input Validation for Median",
            category="missing_validation",
            instruction=(
                "Fix compute_median in src/stats.py to raise ValueError if the provided list "
                "of numbers is empty. Currently it raises IndexError on empty inputs."
            ),
            source_files={
                "src/stats.py": (
                    "def compute_median(numbers: list[float]) -> float:\n"
                    "    s = sorted(numbers)\n"
                    "    n = len(s)\n"
                    "    mid = n // 2\n"
                    "    if n % 2 == 1:\n"
                    "        return s[mid]\n"
                    "    return (s[mid - 1] + s[mid]) / 2.0\n"
                )
            },
            test_files={
                "tests/test_stats.py": (
                    "import pytest\n"
                    "from src.stats import compute_median\n\n"
                    "def test_odd_median():\n"
                    "    assert compute_median([3.0, 1.0, 2.0]) == 2.0\n\n"
                    "def test_empty_list_raises_value_error():\n"
                    "    with pytest.raises(ValueError):\n"
                    "        compute_median([])\n"
                )
            },
        )
    )

    tasks.append(
        EvalTask(
            task_id="eval_validation_05_username_alphanumeric",
            name="Username Character Set Validation",
            category="missing_validation",
            instruction=(
                "Fix register_username in src/registration.py to enforce that username is "
                "3-20 characters long and contains only alphanumeric characters or "
                "underscores. Raise ValueError otherwise."
            ),
            source_files={
                "src/registration.py": (
                    "def register_username(username: str) -> str:\n    return username.strip()\n"
                )
            },
            test_files={
                "tests/test_registration.py": (
                    "import pytest\n"
                    "from src.registration import register_username\n\n"
                    "def test_valid_username():\n"
                    "    assert register_username('user_123') == 'user_123'\n\n"
                    "def test_too_short():\n"
                    "    with pytest.raises(ValueError):\n"
                    "        register_username('ab')\n\n"
                    "def test_illegal_characters():\n"
                    "    with pytest.raises(ValueError):\n"
                    "        register_username('user@name!')\n"
                )
            },
        )
    )

    # =========================================================================
    # 4. TYPE ERROR (4 tasks)
    # =========================================================================
    tasks.append(
        EvalTask(
            task_id="eval_type_01_concat_age",
            name="String Integer Concatenation",
            category="type_error",
            instruction=(
                "Fix format_user_label in src/formatter.py to return 'Name: <name>, Age: "
                "<age>' without causing a TypeError when concatenating str and int."
            ),
            source_files={
                "src/formatter.py": (
                    "def format_user_label(name: str, age: int) -> str:\n"
                    "    return 'Name: ' + name + ', Age: ' + age\n"
                )
            },
            test_files={
                "tests/test_formatter.py": (
                    "from src.formatter import format_user_label\n\n"
                    "def test_format_label():\n"
                    "    assert format_user_label('Charlie', 25) == 'Name: Charlie, Age: 25'\n"
                )
            },
        )
    )

    tasks.append(
        EvalTask(
            task_id="eval_type_02_json_set",
            name="JSON Serialization of Set",
            category="type_error",
            instruction=(
                "Fix dump_tags in src/serializer.py so that it converts set instances into "
                "sorted lists before calling json.dumps, preventing TypeError."
            ),
            source_files={
                "src/serializer.py": (
                    "import json\n\n"
                    "def dump_tags(data: dict[str, set[str]]) -> str:\n"
                    "    return json.dumps(data)\n"
                )
            },
            test_files={
                "tests/test_serializer.py": (
                    "import json\n"
                    "from src.serializer import dump_tags\n\n"
                    "def test_dump_tags():\n"
                    "    result = dump_tags({'tags': {'python', 'swe'}})\n"
                    "    parsed = json.loads(result)\n"
                    "    assert sorted(parsed['tags']) == ['python', 'swe']\n"
                )
            },
        )
    )

    tasks.append(
        EvalTask(
            task_id="eval_type_03_dict_key_tuple",
            name="Unhashable Type as Dict Key",
            category="type_error",
            instruction=(
                "Fix cache_coordinates in src/geo.py so that list coordinates are converted "
                "to immutable tuples before storing as dictionary keys, avoiding TypeError: "
                "unhashable type: 'list'."
            ),
            source_files={
                "src/geo.py": (
                    "def cache_coordinates(\n"
                    "    coord_list: list[float], name: str\n"
                    ") -> dict[tuple[float, ...], str]:\n"
                    "    cache = {}\n"
                    "    cache[coord_list] = name\n"
                    "    return cache\n"
                )
            },
            test_files={
                "tests/test_geo.py": (
                    "from src.geo import cache_coordinates\n\n"
                    "def test_cache_coord():\n"
                    "    c = cache_coordinates([37.7749, -122.4194], 'San Francisco')\n"
                    "    assert (37.7749, -122.4194) in c\n"
                    "    assert c[(37.7749, -122.4194)] == 'San Francisco'\n"
                )
            },
        )
    )

    tasks.append(
        EvalTask(
            task_id="eval_type_04_int_str_comparison",
            name="Incompatible Comparison in Item Filter",
            category="type_error",
            instruction=(
                "Fix filter_above_threshold in src/filter_util.py so that numeric values "
                "passed as string (e.g., '10') are converted to float before comparing with "
                "threshold, avoiding TypeError: '<' not supported between instances of 'str' "
                "and 'int'."
            ),
            source_files={
                "src/filter_util.py": (
                    "def filter_above_threshold(\n"
                    "    values: list[int | str | float], threshold: float\n"
                    ") -> list[float]:\n"
                    "    return [v for v in values if v > threshold]\n"
                )
            },
            test_files={
                "tests/test_filter_util.py": (
                    "from src.filter_util import filter_above_threshold\n\n"
                    "def test_mixed_comparison():\n"
                    "    res = filter_above_threshold([5, '12', 3.5, '20'], 10.0)\n"
                    "    assert [float(x) for x in res] == [12.0, 20.0]\n"
                )
            },
        )
    )

    # =========================================================================
    # 5. OFF BY ONE (4 tasks)
    # =========================================================================
    tasks.append(
        EvalTask(
            task_id="eval_off_by_one_01_pagination",
            name="Pagination Slice Upper Bound",
            category="off_by_one",
            instruction=(
                "Fix paginate_items in src/pagination.py so that page 1 with page_size 5 "
                "returns items[0:5]. Currently it uses items[start:end-1] omitting the 5th "
                "item."
            ),
            source_files={
                "src/pagination.py": (
                    "def paginate_items(\n"
                    "    items: list[int], page: int, page_size: int\n"
                    ") -> list[int]:\n"
                    "    start = (page - 1) * page_size\n"
                    "    end = start + page_size\n"
                    "    return items[start:end - 1]\n"
                )
            },
            test_files={
                "tests/test_pagination.py": (
                    "from src.pagination import paginate_items\n\n"
                    "def test_paginate_page_one():\n"
                    "    items = list(range(10))\n"
                    "    assert paginate_items(items, 1, 5) == [0, 1, 2, 3, 4]\n\n"
                    "def test_paginate_page_two():\n"
                    "    items = list(range(10))\n"
                    "    assert paginate_items(items, 2, 5) == [5, 6, 7, 8, 9]\n"
                )
            },
        )
    )

    tasks.append(
        EvalTask(
            task_id="eval_off_by_one_02_binary_search",
            name="Binary Search Terminal Inclusion",
            category="off_by_one",
            instruction=(
                "Fix binary_search in src/search.py so that it searches while low <= high. "
                "Currently it uses low < high, failing when the target is at high."
            ),
            source_files={
                "src/search.py": (
                    "def binary_search(arr: list[int], target: int) -> int:\n"
                    "    low, high = 0, len(arr) - 1\n"
                    "    while low < high:\n"
                    "        mid = (low + high) // 2\n"
                    "        if arr[mid] == target:\n"
                    "            return mid\n"
                    "        elif arr[mid] < target:\n"
                    "            low = mid + 1\n"
                    "        else:\n"
                    "            high = mid - 1\n"
                    "    return -1\n"
                )
            },
            test_files={
                "tests/test_search.py": (
                    "from src.search import binary_search\n\n"
                    "def test_find_first():\n"
                    "    assert binary_search([10, 20, 30], 10) == 0\n\n"
                    "def test_find_last():\n"
                    "    assert binary_search([10, 20, 30], 30) == 2\n\n"
                    "def test_not_found():\n"
                    "    assert binary_search([10, 20, 30], 99) == -1\n"
                )
            },
        )
    )

    tasks.append(
        EvalTask(
            task_id="eval_off_by_one_03_moving_average",
            name="Moving Window Average Count",
            category="off_by_one",
            instruction=(
                "Fix moving_average in src/moving_avg.py so that each window has length k "
                "and divides by k, not k - 1."
            ),
            source_files={
                "src/moving_avg.py": (
                    "def moving_average(values: list[float], k: int) -> list[float]:\n"
                    "    if len(values) < k or k <= 1:\n"
                    "        return []\n"
                    "    result = []\n"
                    "    for i in range(len(values) - k + 1):\n"
                    "        window_sum = sum(values[i : i + k])\n"
                    "        result.append(window_sum / (k - 1))\n"
                    "    return result\n"
                )
            },
            test_files={
                "tests/test_moving_avg.py": (
                    "from src.moving_avg import moving_average\n\n"
                    "def test_moving_average():\n"
                    "    res = moving_average([2.0, 4.0, 6.0, 8.0], 2)\n"
                    "    assert res == [3.0, 5.0, 7.0]\n"
                )
            },
        )
    )

    tasks.append(
        EvalTask(
            task_id="eval_off_by_one_04_chunk_split",
            name="Chunk Split Remaining Tail",
            category="off_by_one",
            instruction=(
                "Fix split_chunks in src/chunks.py so that any leftover items at the end of "
                "the list are included as the final chunk. Currently it drops the leftover "
                "items."
            ),
            source_files={
                "src/chunks.py": (
                    "def split_chunks(items: list[str], size: int) -> list[list[str]]:\n"
                    "    chunks = []\n"
                    "    full_chunks = len(items) // size\n"
                    "    for i in range(full_chunks):\n"
                    "        chunks.append(items[i * size : (i + 1) * size])\n"
                    "    return chunks\n"
                )
            },
            test_files={
                "tests/test_chunks.py": (
                    "from src.chunks import split_chunks\n\n"
                    "def test_even_chunks():\n"
                    "    expected = [['a', 'b'], ['c', 'd']]\n"
                    "    assert split_chunks(['a', 'b', 'c', 'd'], 2) == expected\n\n"
                    "def test_odd_chunk_tail():\n"
                    "    expected = [['a', 'b'], ['c', 'd'], ['e']]\n"
                    "    assert split_chunks(['a', 'b', 'c', 'd', 'e'], 2) == expected\n"
                )
            },
        )
    )

    # =========================================================================
    # 6. EDGE CASE (4 tasks)
    # =========================================================================
    tasks.append(
        EvalTask(
            task_id="eval_edge_01_empty_string_first_char",
            name="Empty String Character Extractor",
            category="edge_case",
            instruction=(
                "Fix get_first_char in src/string_ops.py so that it returns an empty string "
                "'' when input is empty, instead of crashing with IndexError."
            ),
            source_files={
                "src/string_ops.py": ("def get_first_char(text: str) -> str:\n    return text[0]\n")
            },
            test_files={
                "tests/test_string_ops.py": (
                    "from src.string_ops import get_first_char\n\n"
                    "def test_normal_string():\n"
                    "    assert get_first_char('hello') == 'h'\n\n"
                    "def test_empty_string():\n"
                    "    assert get_first_char('') == ''\n"
                )
            },
        )
    )

    tasks.append(
        EvalTask(
            task_id="eval_edge_02_century_leap_year",
            name="Century Leap Year Rule",
            category="edge_case",
            instruction=(
                "Fix is_leap_year in src/calendar_util.py so that century years divisible by "
                "100 are leap years ONLY if also divisible by 400 (e.g. 2000 is leap, 1900 "
                "is not)."
            ),
            source_files={
                "src/calendar_util.py": (
                    "def is_leap_year(year: int) -> bool:\n    return year % 4 == 0\n"
                )
            },
            test_files={
                "tests/test_calendar_util.py": (
                    "from src.calendar_util import is_leap_year\n\n"
                    "def test_regular_leap():\n"
                    "    assert is_leap_year(2024) is True\n\n"
                    "def test_century_not_leap():\n"
                    "    assert is_leap_year(1900) is False\n\n"
                    "def test_quad_century_leap():\n"
                    "    assert is_leap_year(2000) is True\n"
                )
            },
        )
    )

    tasks.append(
        EvalTask(
            task_id="eval_edge_03_zero_division_guard",
            name="Safe Ratio with Zero Fallback",
            category="edge_case",
            instruction=(
                "Fix safe_ratio in src/metrics_ratio.py to return 0.0 when denominator is "
                "0.0 or negative, instead of crashing."
            ),
            source_files={
                "src/metrics_ratio.py": (
                    "def safe_ratio(num: float, den: float) -> float:\n    return num / den\n"
                )
            },
            test_files={
                "tests/test_metrics_ratio.py": (
                    "from src.metrics_ratio import safe_ratio\n\n"
                    "def test_positive_ratio():\n"
                    "    assert safe_ratio(10.0, 2.0) == 5.0\n\n"
                    "def test_zero_denominator():\n"
                    "    assert safe_ratio(10.0, 0.0) == 0.0\n\n"
                    "def test_negative_denominator():\n"
                    "    assert safe_ratio(10.0, -5.0) == 0.0\n"
                )
            },
        )
    )

    tasks.append(
        EvalTask(
            task_id="eval_edge_04_single_element_list",
            name="Single Element Variance Guard",
            category="edge_case",
            instruction=(
                "Fix sample_variance in src/variance.py so that it returns 0.0 when "
                "len(values) < 2, instead of dividing by zero (n - 1)."
            ),
            source_files={
                "src/variance.py": (
                    "def sample_variance(values: list[float]) -> float:\n"
                    "    mean = sum(values) / len(values)\n"
                    "    return sum((x - mean) ** 2 for x in values) / (len(values) - 1)\n"
                )
            },
            test_files={
                "tests/test_variance.py": (
                    "from src.variance import sample_variance\n\n"
                    "def test_multiple_elements():\n"
                    "    assert sample_variance([2.0, 4.0]) == 2.0\n\n"
                    "def test_single_element():\n"
                    "    assert sample_variance([42.0]) == 0.0\n\n"
                    "def test_empty_list():\n"
                    "    assert sample_variance([]) == 0.0\n"
                )
            },
        )
    )

    # =========================================================================
    # 7. SMALL FEATURE (5 tasks)
    # =========================================================================
    tasks.append(
        EvalTask(
            task_id="eval_feature_01_case_insensitive_find",
            name="Case-Insensitive Substring Finder",
            category="small_feature",
            instruction=(
                "Add an optional case_sensitive: bool = True parameter to find_keyword in "
                "src/keyword_finder.py. When case_sensitive is False, perform case- "
                "insensitive matching."
            ),
            source_files={
                "src/keyword_finder.py": (
                    "def find_keyword(text: str, keyword: str) -> bool:\n"
                    "    return keyword in text\n"
                )
            },
            test_files={
                "tests/test_keyword_finder.py": (
                    "from src.keyword_finder import find_keyword\n\n"
                    "def test_default_case_sensitive():\n"
                    "    assert find_keyword('Hello World', 'world') is False\n\n"
                    "def test_explicit_case_insensitive():\n"
                    "    assert (\n"
                    "        find_keyword('Hello World', 'world', case_sensitive=False) is True\n"
                    "    )\n"
                )
            },
        )
    )

    tasks.append(
        EvalTask(
            task_id="eval_feature_02_reverse_sort_option",
            name="Sort Function Reverse Option",
            category="small_feature",
            instruction=(
                "Add an optional reverse: bool = False parameter to sort_records in "
                "src/sorter.py to support sorting in descending order when reverse=True."
            ),
            source_files={
                "src/sorter.py": (
                    "def sort_records(records: list[int]) -> list[int]:\n"
                    "    return sorted(records)\n"
                )
            },
            test_files={
                "tests/test_sorter.py": (
                    "from src.sorter import sort_records\n\n"
                    "def test_default_sort():\n"
                    "    assert sort_records([3, 1, 2]) == [1, 2, 3]\n\n"
                    "def test_reverse_sort():\n"
                    "    assert sort_records([3, 1, 2], reverse=True) == [3, 2, 1]\n"
                )
            },
        )
    )

    tasks.append(
        EvalTask(
            task_id="eval_feature_03_custom_delimiter",
            name="Custom Delimiter in Line Splitter",
            category="small_feature",
            instruction=(
                "Add an optional delimiter: str = ',' parameter to parse_csv_line in "
                "src/csv_parser.py so users can split by custom delimiters like tab or pipe."
            ),
            source_files={
                "src/csv_parser.py": (
                    "def parse_csv_line(line: str) -> list[str]:\n"
                    "    return [item.strip() for item in line.split(',')]\n"
                )
            },
            test_files={
                "tests/test_csv_parser.py": (
                    "from src.csv_parser import parse_csv_line\n\n"
                    "def test_default_comma():\n"
                    "    expected = ['apple', 'banana', 'cherry']\n"
                    "    assert parse_csv_line('apple, banana, cherry') == expected\n\n"
                    "def test_custom_pipe():\n"
                    "    expected = ['apple', 'banana', 'cherry']\n"
                    "    res = parse_csv_line('apple | banana | cherry', delimiter='|')\n"
                    "    assert res == expected\n"
                )
            },
        )
    )

    tasks.append(
        EvalTask(
            task_id="eval_feature_04_query_limit",
            name="Query Results Max Limit",
            category="small_feature",
            instruction=(
                "Add an optional limit: int | None = None parameter to query_items in "
                "src/query.py so that if limit is provided, at most limit items are "
                "returned."
            ),
            source_files={
                "src/query.py": (
                    "def query_items(data: list[str], prefix: str) -> list[str]:\n"
                    "    return [d for d in data if d.startswith(prefix)]\n"
                )
            },
            test_files={
                "tests/test_query.py": (
                    "from src.query import query_items\n\n"
                    "def test_no_limit():\n"
                    "    items = ['apple', 'apricot', 'avocado', 'banana']\n"
                    "    assert query_items(items, 'a') == ['apple', 'apricot', 'avocado']\n\n"
                    "def test_with_limit():\n"
                    "    items = ['apple', 'apricot', 'avocado', 'banana']\n"
                    "    assert query_items(items, 'a', limit=2) == ['apple', 'apricot']\n"
                )
            },
        )
    )

    tasks.append(
        EvalTask(
            task_id="eval_feature_05_metadata_tags",
            name="Metadata Tagging Support",
            category="small_feature",
            instruction=(
                "Add an optional tags: list[str] | None = None parameter to create_document "
                "in src/document.py. If tags is None, default to an empty list in the "
                "returned dictionary."
            ),
            source_files={
                "src/document.py": (
                    "from typing import Any\n\n"
                    "def create_document(title: str, content: str) -> dict[str, Any]:\n"
                    "    return {'title': title, 'content': content}\n"
                )
            },
            test_files={
                "tests/test_document.py": (
                    "from src.document import create_document\n\n"
                    "def test_create_without_tags():\n"
                    "    doc = create_document('Doc1', 'Text')\n"
                    "    assert doc == {'title': 'Doc1', 'content': 'Text', 'tags': []}\n\n"
                    "def test_create_with_tags():\n"
                    "    doc = create_document('Doc2', 'Text', tags=['v1', 'draft'])\n"
                    "    assert doc['tags'] == ['v1', 'draft']\n"
                )
            },
        )
    )

    return tuple(tasks)


_CACHED_TASKS: tuple[EvalTask, ...] | None = None


def get_evaluation_tasks() -> tuple[EvalTask, ...]:
    """Return all 32 unseen evaluation tasks across the 7 required categories."""
    global _CACHED_TASKS
    if _CACHED_TASKS is None:
        _CACHED_TASKS = _build_tasks()
    return _CACHED_TASKS
