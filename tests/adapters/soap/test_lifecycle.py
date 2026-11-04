from __future__ import annotations

import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from mission_planner.plugins.twin.soap_adapter.lifecycle import (
    GitHubReleaseSource,
    ReleaseInfo,
    SoapLifecycle,
    SoapUnavailableError,
)


class FakeSource:
    def __init__(self, release: ReleaseInfo) -> None:
        self.release = release
        self.calls = 0

    def latest_stable(self) -> ReleaseInfo:
        self.calls += 1
        return self.release


class FailingSource:
    def latest_stable(self) -> ReleaseInfo:
        raise OSError("offline")


class FakeBuilder:
    def __init__(self) -> None:
        self.calls = 0
        self.fail = False

    def stage(self, release: ReleaseInfo, candidate: Path) -> dict[str, object]:
        self.calls += 1
        if self.fail:
            raise RuntimeError("staging failed")
        (candidate / "source").mkdir()
        (candidate / "source" / "release.txt").write_text(release.tag, encoding="utf-8")
        (candidate / "build").mkdir()
        executable = candidate / "build" / "soap"
        executable.write_text(f"binary {release.commit}", encoding="utf-8")
        executable.chmod(0o755)
        return {
            "release": release.tag,
            "commit": release.commit,
            "source_policy": "upstream",
            "certified": True,
        }


def release(tag: str, character: str) -> ReleaseInfo:
    return ReleaseInfo(tag, character * 40)


class LifecycleTests(unittest.TestCase):
    def test_execution_requires_upstream_source_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            lifecycle = SoapLifecycle(temporary, release_source=FakeSource(release("v1.0.0", "a")),
                                      builder=FakeBuilder())
            lifecycle.ensure_ready()
            saved = json.loads(lifecycle.status_path.read_text())
            saved['active'].pop('source_policy')
            lifecycle.status_path.write_text(json.dumps(saved))
            self.assertEqual(lifecycle.status()['state'], 'SOURCE_MISMATCH')
            with self.assertRaises(SoapUnavailableError):
                lifecycle.ensure_ready(check_updates=False)

    def test_only_stable_semantic_github_releases_are_candidates(self) -> None:
        releases = [
            {"tag_name": "v9.0.0", "draft": True, "prerelease": False},
            {"tag_name": "v8.0.0", "draft": False, "prerelease": True},
            {"tag_name": "v7.0.0-rc1", "draft": False, "prerelease": False},
            {"tag_name": "master", "draft": False, "prerelease": False},
            {
                "tag_name": "v1.2.3",
                "draft": False,
                "prerelease": False,
                "published_at": "2026-01-01T00:00:00Z",
                "html_url": "https://example.invalid/v1.2.3",
            },
        ]
        response = io.StringIO(json.dumps(releases))
        with patch(
            "mission_planner.plugins.twin.soap_adapter.lifecycle.urlopen",
            return_value=response,
        ), patch(
            "mission_planner.plugins.twin.soap_adapter.lifecycle._remote_commit",
            return_value="a" * 40,
        ) as resolve:
            found = GitHubReleaseSource().latest_stable()
        self.assertEqual(found.tag, "v1.2.3")
        resolve.assert_called_once_with(
            "https://github.com/afraerman/soap_development.git",
            "refs/tags/v1.2.3",
        )

    def test_offline_fallback_and_failed_staging_preserve_active(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = FakeSource(release("v1.0.0", "a"))
            builder = FakeBuilder()
            lifecycle = SoapLifecycle(root, release_source=source, builder=builder)
            lifecycle.ensure_ready()
            original = lifecycle.executable.read_bytes()

            lifecycle.release_source = FailingSource()
            state = lifecycle.ensure_ready()
            self.assertEqual(state["state"], "READY_WITH_UPDATE_ERROR")
            self.assertEqual(lifecycle.executable.read_bytes(), original)

            source.release = release("v2.0.0", "b")
            lifecycle.release_source = source
            builder.fail = True
            state = lifecycle.ensure_ready()
            self.assertEqual(state["last_update"]["status"], "UPDATE_FAILED")
            self.assertEqual(lifecycle.executable.read_bytes(), original)

    def test_moved_tag_is_not_installed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = FakeSource(release("v1.0.0", "a"))
            builder = FakeBuilder()
            lifecycle = SoapLifecycle(temporary, release_source=source, builder=builder)
            lifecycle.ensure_ready()
            source.release = release("v1.0.0", "b")
            state = lifecycle.ensure_ready()
            self.assertEqual(state["state"], "RELEASE_TAG_CHANGED")
            self.assertEqual(builder.calls, 1)
            self.assertEqual(state["active"]["commit"], "a" * 40)

    def test_rollback_swaps_two_certified_releases(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = FakeSource(release("v1.0.0", "a"))
            lifecycle = SoapLifecycle(temporary, release_source=source, builder=FakeBuilder())
            lifecycle.ensure_ready()
            source.release = release("v2.0.0", "b")
            lifecycle.ensure_ready()
            state = lifecycle.rollback()
            self.assertEqual(state["active"]["release"], "v1.0.0")
            self.assertEqual(state["previous"]["release"], "v2.0.0")

    def test_concurrent_check_builds_once(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = FakeSource(release("v1.0.0", "a"))
            builder = FakeBuilder()
            lifecycles = [
                SoapLifecycle(temporary, release_source=source, builder=builder)
                for _ in range(2)
            ]
            errors: list[BaseException] = []

            def check(item: SoapLifecycle) -> None:
                try:
                    item.ensure_ready()
                except BaseException as exc:  # pragma: no cover - reported by assertion
                    errors.append(exc)

            threads = [threading.Thread(target=check, args=(item,)) for item in lifecycles]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual(errors, [])
            self.assertEqual(builder.calls, 1)


if __name__ == "__main__":
    unittest.main()
