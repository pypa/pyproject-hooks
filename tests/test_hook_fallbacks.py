from os.path import abspath, dirname
from os.path import join as pjoin
from pathlib import Path
from subprocess import CalledProcessError
from zipfile import ZipFile

import pytest
from testpath import assert_isfile, modified_env
from testpath.tempdir import TemporaryDirectory

from pyproject_hooks import BuildBackendHookCaller, HookMissing
from tests.compat import tomllib

SAMPLES_DIR = pjoin(dirname(abspath(__file__)), "samples")
BUILDSYS_PKGS = pjoin(SAMPLES_DIR, "buildsys_pkgs")


def get_hooks(pkg):
    source_dir = pjoin(SAMPLES_DIR, pkg)
    with open(pjoin(source_dir, "pyproject.toml"), "rb") as f:
        data = tomllib.load(f)
    return BuildBackendHookCaller(source_dir, data["build-system"]["build-backend"])


def test_get_requires_for_build_wheel():
    hooks = get_hooks("pkg2")
    with modified_env({"PYTHONPATH": BUILDSYS_PKGS}):
        res = hooks.get_requires_for_build_wheel({})
    assert res == []


def test_get_requires_for_build_editable():
    hooks = get_hooks("pkg2")
    with modified_env({"PYTHONPATH": BUILDSYS_PKGS}):
        res = hooks.get_requires_for_build_editable({})
    assert res == []


def test_get_requires_for_build_sdist():
    hooks = get_hooks("pkg2")
    with modified_env({"PYTHONPATH": BUILDSYS_PKGS}):
        res = hooks.get_requires_for_build_sdist({})
    assert res == []


def test_prepare_metadata_for_build_wheel():
    hooks = get_hooks("pkg2")
    with TemporaryDirectory() as metadatadir:
        with modified_env({"PYTHONPATH": BUILDSYS_PKGS}):
            hooks.prepare_metadata_for_build_wheel(metadatadir, {})

        assert_isfile(pjoin(metadatadir, "pkg2-0.5.dist-info", "METADATA"))


def test_reuse_wheel_for_matching_metadata(tmp_path):
    hooks = get_hooks("pkg2")
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    with modified_env({"PYTHONPATH": BUILDSYS_PKGS}):
        info = hooks.prepare_metadata_for_build_wheel(str(tmp_path))
        # Preparing another distribution must not discard this wheel.
        get_hooks("pkg1").prepare_metadata_for_build_wheel(str(tmp_path), {})
    # Reusing the wheel works even when the backend is no longer available.
    with modified_env({"PYTHONPATH": ""}):
        wheel = hooks.build_wheel(str(wheels), metadata_directory=str(tmp_path / info))
    with ZipFile(wheels / wheel) as archive:
        assert (
            archive.read("pkg2-0.5.dist-info/METADATA")
            == (tmp_path / info / "METADATA").read_bytes()
        )


@pytest.mark.parametrize("build", ["build_wheel", "build_editable"])
def test_only_reuse_wheel_for_its_own_metadata(build, tmp_path):
    metadata = tmp_path / "metadata"
    wheels = tmp_path / "wheels"
    metadata.mkdir()
    wheels.mkdir()
    native = get_hooks("pkg1")
    fallback = get_hooks("pkg2")
    with modified_env({"PYTHONPATH": BUILDSYS_PKGS}):
        fallback.prepare_metadata_for_build_wheel(str(metadata))
        info = getattr(native, f"prepare_metadata_for_{build}")(str(metadata), {})
        wheel = getattr(native, build)(
            str(wheels), metadata_directory=str(metadata / info)
        )
    assert info == "pkg1-0.5.dist-info"
    assert wheel == "pkg1-0.5-py2.py3-none-any.whl"
    with ZipFile(wheels / wheel) as archive:
        assert (
            archive.read(f"{info}/METADATA")
            == (metadata / info / "METADATA").read_bytes()
        )
        source = Path(SAMPLES_DIR, "pkg1").resolve()
        if build == "build_editable":
            assert archive.read("pkg1.pth") == f"{source}\n".encode()
            assert "pkg1.py" not in archive.namelist()
        else:
            assert archive.read("pkg1.py") == (source / "pkg1.py").read_bytes()
            assert "pkg1.pth" not in archive.namelist()


def test_prepare_metadata_for_build_editable():
    hooks = get_hooks("pkg3")
    with TemporaryDirectory() as metadatadir:
        with modified_env({"PYTHONPATH": BUILDSYS_PKGS}):
            hooks.prepare_metadata_for_build_editable(metadatadir, {})

        assert_isfile(pjoin(metadatadir, "pkg3-0.5.dist-info", "METADATA"))


def test_prepare_metadata_for_build_editable_missing_build_editable():
    hooks = get_hooks("pkg2")
    with TemporaryDirectory() as metadatadir:
        with modified_env({"PYTHONPATH": BUILDSYS_PKGS}):
            # pkg2's build system does not have build_editable
            with pytest.raises(HookMissing) as exc_info:
                hooks.prepare_metadata_for_build_editable(metadatadir, {})

            e = exc_info.value
            assert "build_editable" == e.hook_name
            assert "build_editable" == str(e)


def test_prepare_metadata_for_build_wheel_no_fallback():
    hooks = get_hooks("pkg2")

    with TemporaryDirectory() as metadatadir:
        with modified_env({"PYTHONPATH": BUILDSYS_PKGS}):
            with pytest.raises(HookMissing) as exc_info:
                hooks.prepare_metadata_for_build_wheel(
                    metadatadir, {}, _allow_fallback=False
                )

            e = exc_info.value
            assert "prepare_metadata_for_build_wheel" == e.hook_name
            assert "prepare_metadata_for_build_wheel" in str(e)


def test_prepare_metadata_for_build_editable_no_fallback():
    hooks = get_hooks("pkg2")

    with TemporaryDirectory() as metadatadir:
        with modified_env({"PYTHONPATH": BUILDSYS_PKGS}):
            with pytest.raises(HookMissing) as exc_info:
                hooks.prepare_metadata_for_build_editable(
                    metadatadir, {}, _allow_fallback=False
                )

            e = exc_info.value
            assert "prepare_metadata_for_build_editable" == e.hook_name
            assert "prepare_metadata_for_build_editable" in str(e)


@pytest.fixture
def wheel_backend(tmp_path):
    (tmp_path / "backend.py").write_text(
        """import os
from pathlib import Path
from zipfile import ZipFile

def build_wheel(wheel_directory, config_settings, metadata_directory=None):
    path = Path(wheel_directory) / "demo-1-py3-none-any.whl"
    failure = (config_settings or {}).get("interrupt")
    if failure == "partial":
        path.write_bytes(b"partial")
        raise RuntimeError("interrupted build")
    with ZipFile(path, "w") as z:
        z.writestr("demo-1.dist-info/METADATA", "Name: demo")
        payload = "value = 1" if metadata_directory is None else "value = 2"
        z.writestr("demo.py", "value = 0" if failure else payload)
    os.utime(path, (1700000000, 1700000000))
    if failure:
        raise RuntimeError("interrupted build")
    return path.name

build_editable = build_wheel
""",
        encoding="utf-8",
    )
    return BuildBackendHookCaller(str(tmp_path), "backend", backend_path=["."])


@pytest.mark.parametrize("damage", ["legacy", "invalid", "changed", "missing"])
def test_stale_fallback_artifacts_trigger_rebuild(wheel_backend, tmp_path, damage):
    info = wheel_backend.prepare_metadata_for_build_wheel(str(tmp_path))
    marker = tmp_path / "PYPROJECT_HOOKS_ALREADY_BUILT_WHEEL"
    metadata = tmp_path / info / "METADATA"
    if damage == "legacy":
        marker.write_bytes(b"")
    elif damage == "invalid":
        marker.write_bytes(b"{}")
    elif damage == "changed":
        metadata.write_bytes(b"Name: different")
    else:
        metadata.unlink()

    wheels = tmp_path / "wheels"
    wheels.mkdir()
    name = wheel_backend.build_wheel(
        str(wheels), metadata_directory=str(tmp_path / info)
    )
    with ZipFile(wheels / name) as archive:
        assert archive.read("demo.py") == b"value = 2"


@pytest.mark.parametrize("build", ["build_wheel", "build_editable"])
@pytest.mark.parametrize("failure", ["partial", "after_close"])
def test_failed_prepare_invalidates_previous_wheel(
    wheel_backend, build, failure, tmp_path, capfd
):
    prepare = getattr(wheel_backend, f"prepare_metadata_for_{build}")
    info = prepare(str(tmp_path))
    cached = tmp_path / "demo-1-py3-none-any.whl"
    before = cached.stat()
    with pytest.raises(CalledProcessError):
        prepare(str(tmp_path), {"interrupt": failure})
    assert "RuntimeError: interrupted build" in capfd.readouterr().err
    if failure == "after_close":
        # The failed wheel has different code but the same metadata and file stats.
        assert cached.stat().st_size == before.st_size
        assert cached.stat().st_mtime_ns == before.st_mtime_ns
        with ZipFile(cached) as archive:
            assert archive.read("demo.py") == b"value = 0"
            assert (
                archive.read(f"{info}/METADATA")
                == (tmp_path / info / "METADATA").read_bytes()
            )

    wheels = tmp_path / "wheels"
    wheels.mkdir()
    name = getattr(wheel_backend, build)(
        str(wheels), metadata_directory=str(tmp_path / info)
    )
    with ZipFile(wheels / name) as archive:
        assert archive.read("demo.py") == b"value = 2"


@pytest.mark.parametrize("kind", ["wheel", "editable"])
@pytest.mark.parametrize("add_entry_points", [False, True])
def test_native_metadata_replaces_fallback(
    wheel_backend, tmp_path, kind, add_entry_points
):
    fallback = kind if add_entry_points else "wheel"
    getattr(wheel_backend, f"prepare_metadata_for_build_{fallback}")(str(tmp_path))
    files = {"METADATA": b"Name: demo"}
    if add_entry_points:
        # The mode, directory name and METADATA bytes are all unchanged.
        files["entry_points.txt"] = b"[console_scripts]\napp=demo:main\n"
    elif kind == "wheel":
        files["METADATA"] += b"\nSummary: new"
    payload = "demo.pth" if kind == "editable" else "demo.py"
    (tmp_path / "native.py").write_text(
        f"""from pathlib import Path
from zipfile import ZipFile

def prepare_metadata_for_build_{kind}(metadata_directory, config_settings):
    info = Path(metadata_directory) / "demo-1.dist-info"
    info.mkdir(exist_ok=True)
    for name, data in {files!r}.items():
        (info / name).write_bytes(data)
    return info.name

def build_{kind}(wheel_directory, config_settings, metadata_directory=None):
    path = Path(wheel_directory) / "demo-1-py3-none-any.whl"
    with ZipFile(path, "w") as z:
        for file in Path(metadata_directory).iterdir():
            z.write(file, "demo-1.dist-info/" + file.name)
        z.writestr({payload!r}, "new")
    return path.name
""",
        encoding="utf-8",
    )
    hooks = BuildBackendHookCaller(str(tmp_path), "native", backend_path=["."])
    info = getattr(hooks, f"prepare_metadata_for_build_{kind}")(str(tmp_path))
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    name = getattr(hooks, f"build_{kind}")(
        str(wheels), metadata_directory=str(tmp_path / info)
    )
    with ZipFile(wheels / name) as archive:
        for filename, data in files.items():
            assert archive.read(f"{info}/{filename}") == data
        assert archive.read(payload) == b"new"
