from os.path import abspath, dirname
from os.path import join as pjoin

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
    # Reusing the wheel works even when the backend is no longer available.
    with modified_env({"PYTHONPATH": ""}):
        wheel = hooks.build_wheel(str(wheels), metadata_directory=str(tmp_path / info))
    assert (wheels / wheel).is_file()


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
        getattr(native, f"prepare_metadata_for_{build}")(str(metadata), {})
        wheel = getattr(native, build)(
            str(wheels), metadata_directory=str(metadata / "pkg1-0.5.dist-info")
        )
    assert wheel == "pkg1-0.5-py2.py3-none-any.whl"
    assert (wheels / wheel).is_file()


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
