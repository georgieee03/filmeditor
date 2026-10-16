import fcntl
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from scripts import maintenance


class MaintenanceTest(unittest.TestCase):
    def test_reference_size_bound_is_checked_before_hashing(self):
        path = self.library / 'project.json'
        with path.open('wb') as stream:
            stream.truncate(maintenance.MAX_REFERENCE_FILE_BYTES + 1)
        with patch('scripts.maintenance._fingerprint_at') as fingerprint:
            with self.assertRaises(maintenance.MaintenanceError):
                maintenance._read_reference_file(path, self.library, [0])
            fingerprint.assert_not_called()

    def test_dynamic_scene_protects_cross_project_cache(self):
        scene = self.library / 'scenes' / 'test' / 'index.html'
        scene.parent.mkdir(parents=True)
        scene.write_text('<script>window.asset = ["cache", "thumb"].join("/")</script>')
        path = 'projects/another/cache/thumb-0123456789abcdef.jpg'
        self.assertIn(path, maintenance._scan_references(self.library, [path]))

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.repo = self.base / "repo"
        self.library = self.base / "library"
        for name in ("film", "scripts", "tests"):
            (self.repo / name).mkdir(parents=True, exist_ok=True)
        (self.library / ".film").mkdir(parents=True)
        (self.library / "project.json").write_text('{"assets":[]}\n', encoding="utf-8")
        (self.library / ".film" / "server.lock").touch()
        self.now_ns = time.time_ns()
        self.old_ns = self.now_ns - 30 * 24 * 60 * 60 * 1_000_000_000
        self.protected_file = self.repo / "reports" / "maintenance" / "protected-projects.json"

    def tearDown(self):
        self.temp.cleanup()

    def _stale(self, path: Path, content: bytes = b"cache") -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        os.utime(path, ns=(self.old_ns, self.old_ns))
        return path

    def _audit(self, *, extra_protected=None):
        return maintenance.audit(
            self.repo,
            self.library,
            now_ns=self.now_ns,
            extra_protected=extra_protected or set(),
            protected_file=self.protected_file,
        )

    def _plan(self, *, extra_protected=None):
        return maintenance.build_plan(self._audit(extra_protected=extra_protected))

    def _apply(self, plan, *, process_probe=None, lsof_probe=None, now_ns=None):
        return maintenance.apply_plan(
            plan,
            repo=self.repo,
            library=self.library,
            apply=True,
            protected_file=self.protected_file,
            process_probe=process_probe or (lambda _library: []),
            lsof_probe=lsof_probe or (lambda _paths: set()),
            now_ns=now_ns or self.now_ns + 1,
        )

    @patch("scripts.maintenance._tracked_paths", return_value=set())
    def test_changed_file_is_skipped_by_exact_fingerprint(self, _tracked):
        path = self._stale(self.repo / "film" / "__pycache__" / "editor.cpython-312.pyc")
        plan = self._plan()
        path.write_bytes(b"other")
        os.utime(path, ns=(self.old_ns, self.old_ns))

        result = self._apply(plan)

        self.assertTrue(path.exists())
        source_result = next(item for item in result["files"] if item["path"].endswith("editor.cpython-312.pyc"))
        self.assertEqual(source_result["status"], "skipped")
        self.assertIn("changed", source_result["reason"])

    @patch("scripts.maintenance._tracked_paths", return_value=set())
    def test_fresh_bytecode_is_excluded_by_the_same_ttl_as_media(self, _tracked):
        stale = self._stale(self.repo / "film" / "__pycache__" / "old.cpython-312.pyc")
        fresh = self.repo / "film" / "__pycache__" / "fresh.cpython-312.pyc"
        fresh.parent.mkdir(parents=True, exist_ok=True)
        fresh.write_bytes(b"new bytecode")
        recent_ns = self.now_ns - 60 * 1_000_000_000
        os.utime(fresh, ns=(recent_ns, recent_ns))

        result = self._audit()

        self.assertEqual([item["path"] for item in result["source_candidates"]], [
            stale.relative_to(self.repo).as_posix()
        ])

    @patch("scripts.maintenance._tracked_paths", return_value=set())
    def test_symlink_swap_cannot_escape_cache_root(self, _tracked):
        project_id = "a" * 32
        workspace = self.library / "projects" / project_id
        (workspace / ".film").mkdir(parents=True)
        (workspace / "project.json").write_text('{"assets":[]}\n', encoding="utf-8")
        cache_file = self._stale(workspace / "cache" / "thumb-0123456789abcdef.jpg")
        outside = self.base / "outside"
        outside.mkdir()
        victim = self._stale(outside / cache_file.name, b"outside")
        plan = self._plan()
        cache_file.unlink()
        (workspace / "cache").rmdir()
        (workspace / "cache").symlink_to(outside, target_is_directory=True)

        result = self._apply(plan)

        self.assertTrue(victim.exists())
        self.assertTrue((workspace / "cache").is_symlink())
        self.assertTrue(any("unsafe tree" in str(item.get("reason", "")) or "reference scan" in str(item.get("reason", ""))
                            for item in result["deferred"]))

    @patch("scripts.maintenance._tracked_paths", return_value=set())
    def test_project_json_reference_protects_cache(self, _tracked):
        name = "thumb-0123456789abcdef.jpg"
        path = self._stale(self.library / "cache" / name)
        (self.library / "project.json").write_text(json.dumps({"thumbnail": f"cache/{name}"}), encoding="utf-8")
        plan = self._plan()

        result = self._apply(plan)

        self.assertTrue(path.exists())
        media_result = next(item for item in result["files"] if item["path"] == f"cache/{name}")
        self.assertEqual(media_result["status"], "deferred")
        self.assertIn("referenced", media_result["reason"])

    @patch("scripts.maintenance._tracked_paths", return_value=set())
    def test_mlt_workspace_relative_and_private_history_absolute_references(self, _tracked):
        thumb_name = "thumb-1111111111111111.jpg"
        wave_name = "wave-2222222222222222.png"
        thumb = self._stale(self.library / "cache" / thumb_name)
        wave = self._stale(self.library / "cache" / wave_name)
        edits = self.library / "edits"
        edits.mkdir()
        (edits / "timeline.mlt").write_text(
            f'<mlt><producer><property name="resource">../cache/{thumb_name}</property></producer></mlt>',
            encoding="utf-8",
        )
        history = self.library / ".film" / "editor-history.json"
        history.write_text(json.dumps({"waveform": str(wave)}), encoding="utf-8")
        plan = self._plan()

        result = self._apply(plan)

        self.assertTrue(thumb.exists())
        self.assertTrue(wave.exists())
        deferred = {item["path"] for item in result["files"] if item["status"] == "deferred"}
        self.assertIn(f"cache/{thumb_name}", deferred)
        self.assertIn(f"cache/{wave_name}", deferred)

    @patch("scripts.maintenance._tracked_paths", return_value=set())
    def test_scene_file_url_snapshot_mlt_and_embedded_chat_references_protect_cache(self, _tracked):
        project_id = "e" * 32
        workspace = self.library / "projects" / project_id
        (workspace / ".film").mkdir(parents=True)
        (workspace / "project.json").write_text('{"assets":[]}\n', encoding="utf-8")
        names = [
            "thumb-0123456789abcdef.jpg",
            "wave-0123456789abcdef.png",
            "proxy-0123456789abcdef.mp4",
            "source-0123456789abcdef.jpg",
        ]
        paths = [self._stale(workspace / "cache" / name) for name in names]
        (workspace / "scenes" / "verification").mkdir(parents=True)
        (workspace / "scenes" / "verification" / "index.html").write_text(
            f'<img src="file://{paths[0]}">', encoding="utf-8"
        )
        snapshot = workspace / ".film" / "scene-renders" / "snapshot-1"
        snapshot.mkdir(parents=True)
        (snapshot / "timeline.mlt").write_text(
            f'<mlt><producer><property name="resource">/cache/{names[1]}</property></producer></mlt>',
            encoding="utf-8",
        )
        (workspace / ".film" / "chats.json").write_text(
            json.dumps({"history": [{"content": f"The scene used {names[2]} and {names[3]} earlier."}]}),
            encoding="utf-8",
        )
        plan = self._plan()

        result = self._apply(plan)

        self.assertTrue(all(path.exists() for path in paths))
        deferred = {item["path"] for item in result["files"] if item["status"] == "deferred"}
        self.assertEqual(deferred, {f"projects/{project_id}/cache/{name}" for name in names})

    @patch("scripts.maintenance._tracked_paths", return_value=set())
    def test_dynamic_nonempty_scene_retains_project_cache_candidates(self, _tracked):
        project_id = "f" * 32
        workspace = self.library / "projects" / project_id
        (workspace / ".film").mkdir(parents=True)
        (workspace / "project.json").write_text('{"assets":[]}\n', encoding="utf-8")
        path = self._stale(workspace / "cache" / "thumb-0123456789abcdef.jpg")
        scene = workspace / "scenes" / "dynamic" / "index.html"
        scene.parent.mkdir(parents=True)
        scene.write_text("<script>const mediaPath = 'cache/' + assetHash;</script>", encoding="utf-8")
        plan = self._plan()

        result = self._apply(plan)

        self.assertTrue(path.exists())
        item = next(entry for entry in result["files"] if entry["path"].endswith(path.name))
        self.assertEqual(item["status"], "deferred")

    @patch("scripts.maintenance._tracked_paths", return_value=set())
    def test_busy_native_lock_defers_media_but_source_bytecode_is_safe(self, _tracked):
        media = self._stale(self.library / "cache" / "wave-0123456789abcdef.png")
        bytecode = self._stale(self.repo / "scripts" / "__pycache__" / "worker.cpython-312.pyc")
        plan = self._plan()
        lock_fd = os.open(self.library / ".film" / "server.lock", os.O_RDWR)
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            result = self._apply(plan)
        finally:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
            os.close(lock_fd)

        self.assertFalse(bytecode.exists())
        self.assertTrue(media.exists())
        self.assertEqual(result["removed_files"], 1)
        self.assertTrue(any("busy" in item["reason"] for item in result["deferred"]))

    @patch("scripts.maintenance._tracked_paths", return_value=set())
    def test_malformed_history_fails_closed_for_media(self, _tracked):
        path = self._stale(self.library / "cache" / "source-0123456789abcdef.jpg")
        history = self.library / ".film" / "editor-history.json"
        history.write_text("{broken", encoding="utf-8")
        plan = self._plan()

        result = self._apply(plan)

        self.assertTrue(path.exists())
        self.assertTrue(any("reference scan failed closed" in item["reason"] for item in result["deferred"]))

    @patch("scripts.maintenance._tracked_paths", return_value=set())
    def test_preview_analysis_and_frame_source_are_never_selected(self, _tracked):
        paths = [
            self._stale(self.library / "cache" / "preview-0123456789abcdef.mp4"),
            self._stale(self.library / "cache" / "analysis-evidence.png"),
            self._stale(self.library / "cache" / "frame-source-0123456789abcdef.mlt"),
            self._stale(self.library / "exports" / "frame-0123456789ab-5.png"),
            self._stale(self.library / ".film" / "private.json"),
        ]

        result = self._audit()

        self.assertEqual(result["media_candidates"], [])
        self.assertTrue(all(path.exists() for path in paths))

    @patch("scripts.maintenance._tracked_paths", return_value=set())
    def test_tampered_plan_digest_and_disallowed_path_are_rejected(self, _tracked):
        self._stale(self.library / "cache" / "thumb-0123456789abcdef.jpg")
        plan = self._plan()
        plan["media_candidates"][0]["path"] = "cache/preview-0123456789abcdef.mp4"
        with self.assertRaisesRegex(maintenance.MaintenanceError, "integrity digest"):
            maintenance.validate_plan(plan, repo=self.repo, library=self.library, now_ns=self.now_ns + 1)

        plan["plan_sha256"] = maintenance._plan_digest({key: value for key, value in plan.items() if key != "plan_sha256"})
        with self.assertRaisesRegex(maintenance.MaintenanceError, "filename is not allowlisted"):
            maintenance.validate_plan(plan, repo=self.repo, library=self.library, now_ns=self.now_ns + 1)

    @patch("scripts.maintenance._tracked_paths", return_value=set())
    def test_tampered_ttl_cannot_reduce_the_seven_day_floor(self, _tracked):
        self._stale(self.library / "cache" / "thumb-0123456789abcdef.jpg")
        plan = self._plan()
        plan["ttl_days"] = 1
        plan["plan_sha256"] = maintenance._plan_digest({key: value for key, value in plan.items() if key != "plan_sha256"})
        with self.assertRaisesRegex(maintenance.MaintenanceError, "TTL is outside policy bounds"):
            maintenance.validate_plan(plan, repo=self.repo, library=self.library, now_ns=self.now_ns + 1)

    @patch("scripts.maintenance._tracked_paths", return_value=set())
    def test_retained_marker_and_protection_file_exclude_whole_project(self, _tracked):
        project_id = "b" * 32
        workspace = self.library / "projects" / project_id
        (workspace / ".film").mkdir(parents=True)
        (workspace / "project.json").write_text('{"assets":[]}\n', encoding="utf-8")
        path = self._stale(workspace / "cache" / "proxy-0123456789abcdef.mp4")
        (workspace / "RETAINED_EDIT.md").write_text("keep this project", encoding="utf-8")
        self._stale(self.library / "projects" / ("c" * 32) / "cache" / "proxy-0123456789abcdef.mp4")
        self.protected_file.parent.mkdir(parents=True)
        self.protected_file.write_text(json.dumps({"protected_projects": ["c" * 32]}), encoding="utf-8")

        result = self._audit()

        self.assertEqual(result["media_candidates"], [])
        self.assertTrue(path.exists())

    @patch("scripts.maintenance._tracked_paths", return_value=set())
    def test_marker_added_after_plan_blocks_media_removal(self, _tracked):
        project_id = "d" * 32
        workspace = self.library / "projects" / project_id
        (workspace / ".film").mkdir(parents=True)
        (workspace / "project.json").write_text('{"assets":[]}\n', encoding="utf-8")
        cache_file = self._stale(workspace / "cache" / "thumb-0123456789abcdef.jpg")
        plan = self._plan()
        self.assertEqual(len(plan["media_candidates"]), 1)

        (workspace / "RETAINED_EDIT.md").write_text("retain after planning", encoding="utf-8")
        result = self._apply(plan)

        self.assertTrue(cache_file.exists())
        candidate_result = next(item for item in result["files"] if item["path"] == f"projects/{project_id}/cache/{cache_file.name}")
        self.assertEqual(candidate_result["status"], "deferred")
        self.assertIn("live cache and retention policy", candidate_result["reason"])

    @patch("scripts.maintenance._tracked_paths", return_value=set())
    def test_active_workspace_writer_defers_all_media(self, _tracked):
        path = self._stale(self.library / "cache" / "thumb-0123456789abcdef.jpg")
        plan = self._plan()
        result = self._apply(plan, process_probe=lambda _root: [{"pid": 222, "process": "ffmpeg"}])

        self.assertTrue(path.exists())
        self.assertEqual(result["removed_files"], 0)
        self.assertIn("active FilmEditor", result["deferred"][0]["reason"])

    @patch("scripts.maintenance._tracked_paths", return_value=set())
    def test_missing_root_lock_and_open_file_probe_failure_defer_media(self, _tracked):
        path = self._stale(self.library / "cache" / "wave-0123456789abcdef.png")
        plan = self._plan()
        lock = self.library / ".film" / "server.lock"
        lock.unlink()
        result = self._apply(plan)
        self.assertTrue(path.exists())
        self.assertIn("lock unavailable", result["deferred"][0]["reason"])

        external_lock = self.base / "external.lock"
        external_lock.touch()
        lock.symlink_to(external_lock)
        result = self._apply(plan)
        self.assertTrue(path.exists())
        self.assertTrue(any("lock unavailable" in item["reason"] for item in result["deferred"]))
        lock.unlink()
        lock.touch()

        def missing_lsof(_paths):
            raise maintenance.MaintenanceError("open-file check unavailable")

        result = self._apply(plan, lsof_probe=missing_lsof)
        self.assertTrue(path.exists())
        self.assertTrue(any("open-file check failed" in item["reason"] for item in result["deferred"]))

    def test_process_guard_recognizes_editor_and_writer_commands(self):
        self.assertTrue(maintenance._command_runs_media_work("/Applications/FilmEditor.app/Contents/MacOS/FilmEditor"))
        self.assertTrue(maintenance._command_runs_media_work("python3 /workspace/app.py serve --workspace /workspace"))
        self.assertTrue(maintenance._command_runs_media_work("/opt/homebrew/bin/ffmpeg -i /workspace/cache/input"))
        self.assertFalse(maintenance._command_runs_media_work("python3 scripts/maintenance.py apply"))

    @patch("scripts.maintenance._tracked_paths", return_value=set())
    def test_empty_plan_is_valid_and_dry_run_does_not_remove(self, _tracked):
        plan = self._plan()
        maintenance.validate_plan(plan, repo=self.repo, library=self.library, now_ns=self.now_ns + 1)
        result = maintenance.apply_plan(plan, repo=self.repo, library=self.library, apply=False, now_ns=self.now_ns + 1)
        self.assertEqual(result["files"], [])
        self.assertEqual(result["removed_files"], 0)

    @patch("scripts.maintenance._tracked_paths", return_value=set())
    def test_cli_plan_writes_ignored_evidence_and_apply_defaults_to_dry_run(self, _tracked):
        path = self._stale(self.library / "cache" / "thumb-0123456789abcdef.jpg")
        plan_output = io.StringIO()
        with contextlib.redirect_stdout(plan_output):
            self.assertEqual(maintenance.main(["plan", "--repo", str(self.repo), "--library", str(self.library)]), 0)
        plan_result = json.loads(plan_output.getvalue())
        plan_path = Path(plan_result["plan_path"])
        self.assertIn("reports/maintenance", plan_path.as_posix())
        self.assertTrue(plan_path.is_file())

        apply_output = io.StringIO()
        with contextlib.redirect_stdout(apply_output):
            self.assertEqual(maintenance.main(["apply", str(plan_path), "--repo", str(self.repo), "--library", str(self.library)]), 0)
        apply_result = json.loads(apply_output.getvalue())

        self.assertFalse(apply_result["applied"])
        self.assertTrue(path.exists())

    @patch("scripts.maintenance._tracked_paths", return_value=set())
    def test_existing_apply_report_output_is_rejected_before_candidate_removal(self, _tracked):
        candidate = self._stale(self.library / "cache" / "thumb-0123456789abcdef.jpg")
        plan_path = maintenance._write_report(self.repo, "test-plan", self._plan())
        existing = self.repo / "reports" / "maintenance" / "already-exists.json"
        existing.write_text("keep existing report", encoding="utf-8")
        output = io.StringIO()

        with contextlib.redirect_stdout(output):
            status = maintenance.main([
                "apply", str(plan_path), "--repo", str(self.repo),
                "--library", str(self.library), "--apply", "--output", str(existing),
            ])

        self.assertEqual(status, 2)
        self.assertTrue(candidate.exists())
        self.assertEqual(existing.read_text(encoding="utf-8"), "keep existing report")
        self.assertIn("already exists", json.loads(output.getvalue())["error"])

    @patch("scripts.maintenance._tracked_paths", return_value=set())
    def test_unexpected_apply_failure_persists_partial_outcome(self, _tracked):
        candidate = self._stale(self.library / "cache" / "thumb-0123456789abcdef.jpg")
        plan_path = maintenance._write_report(self.repo, "test-plan", self._plan())

        def fail_after_partial_change(*_args, **_kwargs):
            candidate.unlink()
            raise RuntimeError("injected failure after a partial change")

        output = io.StringIO()
        with patch("scripts.maintenance.apply_plan", side_effect=fail_after_partial_change):
            with contextlib.redirect_stdout(output):
                status = maintenance.main([
                    "apply", str(plan_path), "--repo", str(self.repo),
                    "--library", str(self.library), "--apply",
                ])

        self.assertEqual(status, 2)
        result = json.loads(output.getvalue())
        self.assertTrue(result["partial_outcome"])
        self.assertIsNone(result["removed_files"])
        report_path = Path(result["report_path"])
        persisted = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertTrue(persisted["partial_outcome"])
        self.assertEqual(persisted["files"][0]["status"], "missing_at_failure")

    @patch("scripts.maintenance._tracked_paths", return_value=set())
    @patch("scripts.maintenance._active_workspace_processes", return_value=[])
    @patch("scripts.maintenance._lsof_open_paths", return_value=set())
    def test_cli_apply_writes_reserved_report_for_completed_temp_cleanup(
        self, _lsof, _processes, _tracked
    ):
        candidate = self._stale(self.library / "cache" / "thumb-0123456789abcdef.jpg")
        plan_path = maintenance._write_report(self.repo, "test-plan", self._plan())
        output = io.StringIO()

        with contextlib.redirect_stdout(output):
            status = maintenance.main([
                "apply", str(plan_path), "--repo", str(self.repo),
                "--library", str(self.library), "--apply",
            ])

        self.assertEqual(status, 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result["removed_files"], 1)
        self.assertFalse(candidate.exists())
        persisted = json.loads(Path(result["report_path"]).read_text(encoding="utf-8"))
        self.assertEqual(persisted["removed_files"], 1)


if __name__ == "__main__":
    unittest.main()
