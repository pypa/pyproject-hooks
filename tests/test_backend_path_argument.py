from pyproject_hooks import BuildBackendHookCaller


def test_backend_path_string_is_one_entry(tmp_path):
    hooks = BuildBackendHookCaller(
        str(tmp_path), "dummy.backend", backend_path="backend"
    )

    assert hooks.backend_path == [str(tmp_path / "backend")]
