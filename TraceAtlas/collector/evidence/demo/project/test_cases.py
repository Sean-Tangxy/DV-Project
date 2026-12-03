import sys
from unittest.mock import Mock

import pytest

from engine import choose, dispatch


@pytest.mark.parametrize(("number", "expected"), [(-3, 3), (4, 100)], ids=["negative", "positive"])
def test_choose(number, expected, traceatlas_check):
    print("case stdout")
    print("case stderr", file=sys.stderr)
    traceatlas_check.pure_equal(choose, (number,), expected)


def test_injected(traceatlas_check):
    client = Mock(return_value="ok")
    assert dispatch(client, 2) == "ok"
    traceatlas_check.mock_called_with(client, 3)


def test_unknown():
    assert choose(-1) == 1


@pytest.fixture
def broken_setup():
    raise RuntimeError("intentional setup failure")


@pytest.fixture
def broken_teardown():
    yield
    raise RuntimeError("intentional teardown failure")


def test_setup(broken_setup):
    pass


def test_teardown(broken_teardown):
    pass


@pytest.mark.skip(reason="fixture skip")
def test_skip():
    pass


@pytest.mark.xfail(reason="fixture expected failure")
def test_xfail():
    assert False


@pytest.mark.xfail(reason="fixture unexpected pass")
def test_xpass():
    assert True


@pytest.mark.xfail(reason="fixture strict unexpected pass", strict=True)
def test_strict_xpass():
    assert True


def test_excluded():
    assert False
