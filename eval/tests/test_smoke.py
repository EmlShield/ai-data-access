import evaluation


def test_package_imports():
    # Smoke test: proves pytest finds the package under src/. Replaced by real tests with MAS-14.
    assert isinstance(evaluation.__version__, str)
