import install_check


def test_python_versions():
    for minor, ok in ((10, False), (11, True), (12, True), (13, True), (14, False)):
        assert (install_check.python_problem((3, minor), 64) == "") is ok
    assert "32-bit" in install_check.python_problem((3, 12), 32)


def test_names_the_package_that_fails():
    def load(name):
        if name == "pygame":
            raise ImportError("no wheel")
    assert install_check.broken_packages(load) == ["pygame: ImportError: no wheel"]
