from inspect import cleandoc
from os import pathsep
from os.path import abspath, dirname
from os.path import join as pjoin
from pathlib import Path
from shutil import copytree

import pytest
from testpath import modified_env
from testpath.tempdir import TemporaryDirectory

from pyproject_hooks import BackendUnavailable, BuildBackendHookCaller
from tests.compat import tomllib

SAMPLES_DIR = pjoin(dirname(abspath(__file__)), "samples")
BUILDSYS_PKGS = pjoin(SAMPLES_DIR, "buildsys_pkgs")
SOURCE_DIR = pjoin(SAMPLES_DIR, "pkg1")


def get_hooks(pkg, backend=None, path=None):
    source_dir = pjoin(SAMPLES_DIR, pkg)
    with open(pjoin(source_dir, "pyproject.toml"), "rb") as f:
        data = tomllib.load(f)
    if backend is None:
        backend = data["build-system"]["build-backend"]
    if path is None:
        path = data["build-system"]["backend-path"]
    return BuildBackendHookCaller(source_dir, backend, path)


@pytest.mark.parametrize(
    "backend_path",
    [
        [".", "subdir"],
        ["../pkg1", "subdir/.."],
    ],
)
def test_backend_path_within_tree(backend_path):
    BuildBackendHookCaller(SOURCE_DIR, "dummy", backend_path)


@pytest.mark.parametrize(
    "backend_path",
    [
        [SOURCE_DIR],
        [".", ".."],
        ["subdir/../.."],
        ["/"],
    ],
)
def test_backend_out_of_tree(backend_path):
    # TODO: Do we want to insist on ValueError, or invent another exception?
    with pytest.raises(Exception):
        BuildBackendHookCaller(SOURCE_DIR, "dummy", backend_path)


@pytest.mark.parametrize("example", ("pkg_intree", "pkg_nested_intree"))
def test_intree_backend(example):
    hooks = get_hooks(example)
    with modified_env({"PYTHONPATH": BUILDSYS_PKGS}):
        res = hooks.get_requires_for_build_sdist({})
    assert res == ["intree_backend_called"]


def test_intree_backend_path_containing_path_separator(tmp_path):
    source_dir = tmp_path / f"project{pathsep}{pathsep}source"
    copytree(Path(SAMPLES_DIR, "pkg_intree"), source_dir)
    hooks = BuildBackendHookCaller(source_dir, "intree_backend", ["backend"])

    assert hooks.get_requires_for_build_sdist({}) == ["intree_backend_called"]


@pytest.mark.parametrize("backend", ("buildsys", "nested.buildsys"))
def test_intree_backend_not_in_path(backend):
    hooks = get_hooks("pkg_intree", backend=backend)
    with modified_env({"PYTHONPATH": BUILDSYS_PKGS}):
        msg = f"Cannot find module {backend!r} in .*pkg_intree.*backend"
        with pytest.raises(BackendUnavailable, match=msg):
            hooks.get_requires_for_build_sdist({})


def test_intree_backend_loaded_from_correct_backend_path():
    """
    PEP 517 establishes that the backend code should be loaded from ``backend-path``,
    and recognizes that not always the environment isolation is perfect
    (e.g. it explicitly mentions ``--system-site-packages``).
    Therefore, even in a situation where a third-party ``MetaPathFinder`` has
    precedence over ``importlib.machinery.PathFinder``, the backend should
    still be loaded from ``backend-path``.
    """
    hooks = get_hooks("pkg_intree", backend="intree_backend")
    with TemporaryDirectory() as tmp:
        invalid = Path(tmp, ".invalid", "intree_backend.py")
        invalid.parent.mkdir()
        invalid.write_text("raise ImportError('Do not import')", encoding="utf-8")
        install_finder_with_sitecustomize(tmp, {"intree_backend": str(invalid)})
        with modified_env({"PYTHONPATH": tmp}):  # Override `sitecustomize`.
            res = hooks.get_requires_for_build_sdist({})
    assert res == ["intree_backend_called"]


def test_intree_backend_importlib_metadata_interoperation():
    pytest.importorskip("importlib.metadata")

    hooks = get_hooks("pkg_intree_metadata", backend="intree_backend")
    assert hooks.get_requires_for_build_sdist({}) == [
        "_test_backend.importlib_metadata",
        "hello",
        "world",
    ]


def test_distribution_mismatch():
    pytest.importorskip("importlib.metadata")

    hooks = get_hooks("distribution_mismatch")
    assert hooks.get_requires_for_build_sdist({}) != ["0.0.1"]


def install_finder_with_sitecustomize(directory, mapping):
    finder = f"""
        import sys
        from importlib.util import spec_from_file_location

        MAPPING = {mapping!r}

        class _Finder:  # MetaPathFinder
            @classmethod
            def find_spec(cls, fullname, path=None, target=None):
                if fullname in MAPPING:
                    return spec_from_file_location(fullname, MAPPING[fullname])

        def install():
            if not any(finder == _Finder for finder in sys.meta_path):
                sys.meta_path.insert(0, _Finder)
    """
    sitecustomize = "import _test_finder_; _test_finder_.install()"
    Path(directory, "_test_finder_.py").write_text(cleandoc(finder), encoding="utf-8")
    Path(directory, "sitecustomize.py").write_text(sitecustomize, encoding="utf-8")


def test_intree_backend_namespace_dir_does_not_shadow_installed_package(tmp_path):
    source_dir = tmp_path / "project"
    source_dir.mkdir()
    # Non-package directories in backend-path (e.g. Docker/packaging scripts or
    # a dir matching a builtin module name) must not shadow real packages/modules.
    (source_dir / "ext_pkg").mkdir()
    (source_dir / "ext_pkg" / "README.txt").write_text(
        "not a package", encoding="utf-8"
    )
    (source_dir / "time").mkdir()
    (source_dir / "_custom_backend.py").write_text(
        cleandoc(
            """
            import time
            from ext_pkg.sub import VALUE

            def get_requires_for_build_sdist(config_settings=None):
                assert callable(time.monotonic)
                return [VALUE]
            """
        ),
        encoding="utf-8",
    )

    ext_site = tmp_path / "site"
    (ext_site / "ext_pkg").mkdir(parents=True)
    (ext_site / "ext_pkg" / "__init__.py").write_text("", encoding="utf-8")
    (ext_site / "ext_pkg" / "sub.py").write_text(
        'VALUE = "from_installed_pkg"\n', encoding="utf-8"
    )

    hooks = BuildBackendHookCaller(str(source_dir), "_custom_backend", ["."])
    with modified_env({"PYTHONPATH": str(ext_site)}):
        assert hooks.get_requires_for_build_sdist({}) == ["from_installed_pkg"]


def test_intree_backend_namespace_dir_combines_split_namespace_packages(tmp_path):
    source_dir = tmp_path / "project"
    (source_dir / "split_ns").mkdir(parents=True)
    (source_dir / "split_ns" / "local_part.py").write_text(
        'LOCAL = "from_local"\n', encoding="utf-8"
    )
    (source_dir / "split_ns" / "local_after.py").write_text(
        'LOCAL_AFTER = "from_local_after"\n', encoding="utf-8"
    )

    ext_site = tmp_path / "site"
    (ext_site / "split_ns").mkdir(parents=True)
    (ext_site / "split_ns" / "external_part.py").write_text(
        'EXTERNAL = "from_external"\n', encoding="utf-8"
    )

    ext_site2 = tmp_path / "site2"
    (ext_site2 / "split_ns").mkdir(parents=True)
    (ext_site2 / "split_ns" / "external_after.py").write_text(
        'EXTERNAL_AFTER = "from_external_after"\n', encoding="utf-8"
    )

    (source_dir / "_custom_backend.py").write_text(
        cleandoc(
            f"""
            import importlib
            import sys
            from split_ns.local_part import LOCAL
            from split_ns.external_part import EXTERNAL

            def get_requires_for_build_sdist(config_settings=None):
                sys.path.append({str(ext_site2)!r})
                importlib.invalidate_caches()
                from split_ns.local_after import LOCAL_AFTER
                from split_ns.external_after import EXTERNAL_AFTER
                return [LOCAL, EXTERNAL, LOCAL_AFTER, EXTERNAL_AFTER]
            """
        ),
        encoding="utf-8",
    )

    hooks = BuildBackendHookCaller(str(source_dir), "_custom_backend", ["."])
    with modified_env({"PYTHONPATH": str(ext_site)}):
        assert hooks.get_requires_for_build_sdist({}) == [
            "from_local",
            "from_external",
            "from_local_after",
            "from_external_after",
        ]


def test_intree_backend_namespace_only_in_backend_path(tmp_path):
    source_dir = tmp_path / "project"
    (source_dir / "local_only_ns").mkdir(parents=True)
    (source_dir / "local_only_ns" / "helper.py").write_text(
        'TAG = "in_tree_ns"\n', encoding="utf-8"
    )
    (source_dir / "_custom_backend.py").write_text(
        cleandoc(
            """
            from local_only_ns.helper import TAG

            def get_requires_for_build_sdist(config_settings=None):
                return [TAG]
            """
        ),
        encoding="utf-8",
    )

    hooks = BuildBackendHookCaller(str(source_dir), "_custom_backend", ["."])
    assert hooks.get_requires_for_build_sdist({}) == ["in_tree_ns"]


def test_intree_backend_namespace_parent_stays_confined_to_backend_path(tmp_path):
    source_dir = tmp_path / "project"
    (source_dir / "ns_backend").mkdir(parents=True)

    ext_site = tmp_path / "site"
    (ext_site / "ns_backend").mkdir(parents=True)
    (ext_site / "ns_backend" / "__init__.py").write_text("", encoding="utf-8")
    (ext_site / "ns_backend" / "api.py").write_text(
        "def get_requires_for_build_sdist(config_settings=None):\n"
        '    return ["from_external"]\n',
        encoding="utf-8",
    )

    hooks = BuildBackendHookCaller(str(source_dir), "ns_backend.api", ["."])
    with modified_env({"PYTHONPATH": str(ext_site)}):
        with pytest.raises(BackendUnavailable, match="Cannot import 'ns_backend.api'"):
            hooks.get_requires_for_build_sdist({})

    # Once present in backend-path, the in-tree namespace backend wins over an
    # external regular package and stays confined across sys.path mutations and
    # invalidate_caches() when an external namespace portion is on sys.path.
    ext_ns_site = tmp_path / "ext_ns_site"
    (ext_ns_site / "ns_backend").mkdir(parents=True)
    (ext_ns_site / "ns_backend" / "ext_only.py").write_text(
        'EXT = "leaked"\n', encoding="utf-8"
    )
    late_ns_site = tmp_path / "late_ns_site"
    (late_ns_site / "ns_backend").mkdir(parents=True)
    (late_ns_site / "ns_backend" / "late_only.py").write_text(
        'LATE = "leaked"\n', encoding="utf-8"
    )
    (source_dir / "ns_backend" / "extra.py").write_text(
        'EXTRA = "from_intree_extra"\n', encoding="utf-8"
    )
    (source_dir / "ns_backend" / "api.py").write_text(
        cleandoc(
            f"""
            import importlib
            import sys

            def get_requires_for_build_sdist(config_settings=None):
                sys.path.append({str(late_ns_site)!r})
                importlib.invalidate_caches()
                from ns_backend.extra import EXTRA
                for leaked_mod in ("ns_backend.ext_only", "ns_backend.late_only"):
                    try:
                        importlib.import_module(leaked_mod)
                    except ModuleNotFoundError:
                        pass
                    else:
                        raise AssertionError(f"leaked {{leaked_mod}}")
                return ["from_intree", EXTRA]
            """
        ),
        encoding="utf-8",
    )
    with modified_env({"PYTHONPATH": str(ext_site)}):
        assert hooks.get_requires_for_build_sdist({}) == [
            "from_intree",
            "from_intree_extra",
        ]

    # Use only the external namespace directory (no regular package shadowing it
    # on PYTHONPATH) so _NamespacePath._recalculate() would leak or drop
    # backend-path if ns_backend.__path__ were not confined.
    with modified_env({"PYTHONPATH": str(ext_ns_site)}):
        assert hooks.get_requires_for_build_sdist({}) == [
            "from_intree",
            "from_intree_extra",
        ]


def test_backend_path_finder_edge_cases(tmp_path, monkeypatch):
    import importlib
    import importlib.machinery
    import importlib.util
    import sys

    from pyproject_hooks._in_process._in_process import _BackendPathFinder

    backend_dir = tmp_path / "backend"
    (backend_dir / "ns_edge").mkdir(parents=True)
    (backend_dir / "reentrant_ns").mkdir(parents=True)
    (backend_dir / "dup_ns").mkdir(parents=True)
    (backend_dir / "time").mkdir(parents=True)
    (backend_dir / "custom_ns_loader_pkg").mkdir(parents=True)
    (backend_dir / "legacy_pkg").mkdir(parents=True)
    (backend_dir / "my_ns_backend").mkdir(parents=True)
    (backend_dir / "ext_regular").mkdir(parents=True)
    (backend_dir / "reg_helper.py").write_text("X = 1\n", encoding="utf-8")
    ext_dir = tmp_path / "ext"
    (ext_dir / "ns_edge").mkdir(parents=True)
    (ext_dir / "ext_regular").mkdir(parents=True)
    (ext_dir / "ext_regular" / "__init__.py").write_text("", encoding="utf-8")

    finder = _BackendPathFinder([str(backend_dir)], "my_backend")

    # 1. Finder not installed on sys.meta_path still returns its own namespace spec
    # and preserves backend_path across invalidate_caches().
    spec_detached = finder.find_spec("ns_edge", None)
    assert spec_detached is not None
    assert list(spec_detached.submodule_search_locations) == [
        str(backend_dir / "ns_edge")
    ]
    importlib.invalidate_caches()
    assert list(spec_detached.submodule_search_locations) == [
        str(backend_dir / "ns_edge")
    ]

    # 2. Custom user loader class named `NamespaceLoader` must NOT be misclassified
    # as stdlib's NamespaceLoader and its exec_module() must execute.
    executed = []

    class NamespaceLoader:
        def create_module(self, spec):
            return None

        def exec_module(self, module):
            executed.append(module.__name__)
            module.LOADED = True

    class CustomNamedLoaderFinder:
        def find_spec(self, fullname, path, target=None):
            if fullname == "custom_ns_loader_pkg":
                spec = importlib.util.spec_from_loader(
                    fullname, NamespaceLoader(), is_package=True
                )
                spec.submodule_search_locations = []
                return spec
            return None

    custom_spec = CustomNamedLoaderFinder().find_spec("custom_ns_loader_pkg", None)
    assert not _BackendPathFinder._is_namespace_spec(custom_spec)

    # 3. Re-entrant downstream finder + raising finder AFTER PathFinder must not run
    # once PathFinder resolves.
    class ReentrantFinder:
        def __init__(self):
            self.reentered = False

        def find_spec(self, fullname, path, target=None):
            if fullname == "reentrant_ns" and not self.reentered:
                self.reentered = True
                assert finder.find_spec("reentrant_ns", None) is None
                assert importlib.util.find_spec("reentrant_ns") is not None
            return None

    class RaisingAfterPathFinder:
        def find_spec(self, fullname, path, target=None):
            raise RuntimeError("finder after PathFinder must not be called")

    reentrant = ReentrantFinder()
    monkeypatch.setattr(
        sys,
        "meta_path",
        [
            finder,
            reentrant,
            CustomNamedLoaderFinder(),
            *sys.meta_path,
            RaisingAfterPathFinder(),
        ],
    )
    monkeypatch.setattr(
        sys, "path", [None, 123, str(backend_dir), str(ext_dir), *sys.path]
    )

    spec_reentrant = finder.find_spec("reentrant_ns", None)
    assert reentrant.reentered
    assert spec_reentrant is not None
    assert list(spec_reentrant.submodule_search_locations) == [
        str(backend_dir / "reentrant_ns")
    ]

    # Importing custom_ns_loader_pkg must invoke our custom NamespaceLoader.exec_module.
    try:
        mod = importlib.import_module("custom_ns_loader_pkg")
        assert executed == ["custom_ns_loader_pkg"]
        assert mod.LOADED is True
    finally:
        sys.modules.pop("custom_ns_loader_pkg", None)

    spec_dedup = finder.find_spec("dup_ns", None)
    assert spec_dedup is not None
    assert list(spec_dedup.submodule_search_locations) == [str(backend_dir / "dup_ns")]

    spec_combined = finder.find_spec("ns_edge", None)
    assert spec_combined is not None
    assert list(spec_combined.submodule_search_locations) == [
        str(backend_dir / "ns_edge"),
        str(ext_dir / "ns_edge"),
    ]
    importlib.invalidate_caches()
    assert list(spec_combined.submodule_search_locations) == [
        str(backend_dir / "ns_edge"),
        str(ext_dir / "ns_edge"),
    ]

    # Builtin module shadowed by a plain dir in backend_dir defers to builtin spec.
    spec_time = finder.find_spec("time", None)
    assert spec_time is not None
    assert spec_time.origin == "built-in"

    # Regular package on sys.path wins over a plain dir in backend_dir via PathFinder.
    spec_ext_reg = finder.find_spec("ext_regular", None)
    assert spec_ext_reg is not None
    assert spec_ext_reg.origin == str(ext_dir / "ext_regular" / "__init__.py")

    # Regular module in backend_dir takes priority (both non-backend and backend).
    spec_reg = finder.find_spec("reg_helper", None)
    assert spec_reg is not None
    assert spec_reg.origin == str(backend_dir / "reg_helper.py")
    reg_backend_finder = _BackendPathFinder([str(backend_dir)], "reg_helper")
    spec_reg_backend = reg_backend_finder.find_spec("reg_helper", None)
    assert spec_reg_backend is not None
    assert spec_reg_backend.origin == str(backend_dir / "reg_helper.py")

    # _wrap_namespace_path is a no-op when search locations lack _path_finder.
    plain_ns_spec = importlib.machinery.ModuleSpec("plain_ns", None, is_package=True)
    plain_ns_spec.submodule_search_locations = []
    assert finder._wrap_namespace_path(plain_ns_spec, True) is plain_ns_spec

    # Missing module (non-backend) returns None; missing backend raises.
    assert finder.find_spec("does_not_exist_xyz", None) is None
    assert finder.find_spec("ns_edge.sub", None) is None
    with pytest.raises(Exception, match="Cannot find module 'my_backend'"):
        finder.find_spec("my_backend", None)

    # Namespace backend parent stays confined to backend_path across invalidate_caches.
    ns_backend_finder = _BackendPathFinder([str(backend_dir)], "my_ns_backend.api")
    spec_parent = ns_backend_finder.find_spec("my_ns_backend", None)
    assert spec_parent is not None
    importlib.invalidate_caches()
    assert list(spec_parent.submodule_search_locations) == [
        str(backend_dir / "my_ns_backend")
    ]

    # 4. Legacy PEP 302 finders (find_module) and finders without find_spec/find_module.
    class EmptyFinder:
        pass

    class LegacyNoMatchFinder:
        def find_module(self, fullname, path=None):
            return None

    class LegacyMatchLoader:
        def load_module(self, fullname):
            raise AssertionError("not called during find_spec")

    class LegacyMatchFinder:
        def __init__(self):
            self.loader = LegacyMatchLoader()

        def find_module(self, fullname, path=None):
            if fullname == "legacy_pkg":
                return self.loader
            return None

    legacy_match = LegacyMatchFinder()
    monkeypatch.setattr(
        sys,
        "meta_path",
        [
            finder,
            EmptyFinder(),
            LegacyNoMatchFinder(),
            legacy_match,
            importlib.machinery.PathFinder,
        ],
    )
    # Non-matching legacy finder falls through cleanly without warnings on any Python.
    spec_after_legacy = finder.find_spec("dup_ns", None)
    assert spec_after_legacy is not None
    assert list(spec_after_legacy.submodule_search_locations) == [
        str(backend_dir / "dup_ns")
    ]
    # Matching legacy finder resolves on Python < 3.12 and is ignored on Python >= 3.12.
    spec_legacy = finder.find_spec("legacy_pkg", None)
    assert spec_legacy is not None
    if sys.version_info < (3, 12):
        assert spec_legacy.loader is legacy_match.loader
    else:
        assert list(spec_legacy.submodule_search_locations) == [
            str(backend_dir / "legacy_pkg")
        ]

    # 5. If PathFinder is absent from sys.meta_path, returns backend_path's own spec.
    monkeypatch.setattr(sys, "meta_path", [finder])
    spec_no_pf = finder.find_spec("dup_ns", None)
    assert spec_no_pf is not None
    assert list(spec_no_pf.submodule_search_locations) == [str(backend_dir / "dup_ns")]


def test_backend_path_finder_legacy_finder_under_warning_error(tmp_path):
    import subprocess
    import sys

    from pyproject_hooks._in_process import _in_proc_script_path

    backend_dir = tmp_path / "backend"
    (backend_dir / "legacy_mod").mkdir(parents=True)

    with _in_proc_script_path() as script_path:
        script_dir = str(Path(script_path).parent)

    code = cleandoc(
        f"""
        import sys
        sys.path.insert(0, {script_dir!r})
        import _in_process

        assert "importlib.util" not in sys.modules

        class LegacyLoader:
            def load_module(self, fullname):
                raise AssertionError("not called")

        class LegacyFinder:
            def __init__(self):
                self.loader = LegacyLoader()

            def find_module(self, fullname, path=None):
                if fullname == "legacy_mod":
                    return self.loader
                return None

        finder = _in_process._BackendPathFinder([{str(backend_dir)!r}], "my_backend")
        legacy = LegacyFinder()
        sys.meta_path = [finder, legacy, *sys.meta_path]

        spec = finder.find_spec("legacy_mod", None)
        assert spec is not None
        if sys.version_info < (3, 12):
            assert spec.loader is legacy.loader
        else:
            assert list(spec.submodule_search_locations) == [
                {str(backend_dir / "legacy_mod")!r}
            ]
        """
    )

    proc = subprocess.run(
        [sys.executable, "-S", "-W", "error", "-c", code],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
