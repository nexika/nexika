"""tabib reads the runners and checkers of the unseen projects (#463): GitLab's job traces, gotestsum, Go
panics and golangci-lint, rustc, clippy, rustdoc, cargo and cargo-deny, unittest, pyflakes, ruff format's
diff, coverage.py, esbuild, commitlint and rumdl; a skipped test's missing module is no missing dependency."""
from __future__ import annotations

import sys

from conftest import PLUGINS

TABIB_ROOT = PLUGINS / "tabib"
if str(TABIB_ROOT) not in sys.path:
    sys.path.insert(0, str(TABIB_ROOT))

from tabib import classify, parse  # noqa: E402


def gh_log(job: str, lines: list[str]) -> str:
    return "\n".join(f"{job}\tRun tests\t2026-10-06T07:17:41.0737615Z {line}" for line in lines)


def gl_log(job: str, lines: list[str]) -> str:
    """A GitLab job trace with timestamps: each line has its stream after the time ('01O ', '00O+')."""
    return "\n".join(f"{job}\ttest\t2026-12-04T16:34:20.570813Z 01E {line}" for line in lines)


def read(text: str, job: str) -> dict:
    return parse.read_log(text)[job]


def places(failures: list[dict]) -> list[tuple]:
    return [(f["framework"], f["test"], f["file"], f["line"]) for f in failures]


# ------------------------------------------------------------------ GitLab

def test_gitlab_trace_lines_lose_their_stream_prefix():
    text = ("lint\ttest\t2026-12-04T16:34:20.570813Z 01O $ ruff check\n"
            "lint\ttest\t2026-12-04T16:34:20.570814Z 00O+section_start:1796402060:step_script\n"
            "lint\ttest\t2026-12-04T16:34:20.570815Z 01E src/a.py:3:1: F401 `os` imported but unused")
    lines = parse.split_jobs(text)["lint"]
    assert lines[0] == "$ ruff check"
    assert lines[1] == "section_start:1796402060:step_script"
    assert places(parse.failures(lines)) == [("ruff", "F401", "src/a.py", 3)]


def test_gitlab_checkout_paths_are_made_relative():
    found = read(gl_log("black", ["would reformat /builds/fdroid/fdroidserver/fdroidserver/nextbuild.py",
                                  "1 file would be reformatted, 91 files would be left unchanged."]),
                 "black")["failures"]
    assert places(found) == [("black", "", "fdroidserver/nextbuild.py", 0)]


# ------------------------------------------------------------------ Python

def test_a_skipped_tests_missing_module_is_no_missing_dependency():
    lines = ["test_parse_ipa (tests.test_update.TestParseIpa.test_parse_ipa) ... skipped \"No module named "
             "'biplist'\"",
             "SKIPPED [1] tests/test_x.py:3: could not import 'yaml': No module named 'yaml'",
             "ModuleNotFoundError: No module named 'requests'"]
    assert parse.missing_modules(lines) == ["requests"]


UNITTEST = [
    "test_ok (tests.test_scanner.ScannerTest.test_ok) ... ok",
    "======================================================================",
    "FAIL: test_allowed (tests.test_scanner.ScannerTest.test_allowed)",
    "Test that only the real URLs are actually allowed.",
    "----------------------------------------------------------------------",
    "Traceback (most recent call last):",
    '  File "/builds/fdroid/fdroidserver/tests/test_scanner.py", line 182, in test_allowed',
    "    self.assertEqual(0, count)",
    "AssertionError: 0 != 1 : https://maven.example/ should pass!",
    "",
    "======================================================================",
    "ERROR: test_vendor (tests.test_fetch_metadata.FetchMetadataTest)",
    "----------------------------------------------------------------------",
    "Traceback (most recent call last):",
    '  File "/builds/fdroid/fdroidserver/sdist/tests/test_fetch_metadata.py", line 135, in test_vendor',
    "    fetch(app)",
    '  File "/builds/fdroid/fdroidserver/sdist/fdroidserver/fetch_metadata.py", line 40, in fetch',
    "    return app['localized']",
    "KeyError: 'localized'",
    "",
    "----------------------------------------------------------------------",
    "Ran 900 tests in 300.1s",
    "",
    "FAILED (failures=1, errors=1, skipped=68)",
]


def test_unittest_failures_and_errors_with_their_test_file_line():
    found = parse.failures(UNITTEST)
    assert places(found) == [
        ("unittest", "tests.test_scanner.ScannerTest.test_allowed", "tests/test_scanner.py", 182),
        ("unittest", "tests.test_fetch_metadata.FetchMetadataTest.test_vendor",
         "tests/test_fetch_metadata.py", 135)]
    assert found[0]["message"] == "AssertionError: 0 != 1 : https://maven.example/ should pass!"
    assert found[1]["message"] == "KeyError: 'localized'"


def test_unittest_failure_without_a_frame_in_its_file_has_no_line():
    found = parse.failures(["FAIL: test_x (tests.test_a.ATest.test_x)", "-" * 70,
                            "Traceback (most recent call last):",
                            '  File "/usr/lib64/python3.14/unittest/mock.py", line 1439, in patched',
                            "AssertionError: 1 != 2", "", "-" * 70, "FAILED (failures=1)"])
    assert places(found) == [("unittest", "tests.test_a.ATest.test_x", "tests/test_a.py", 0)]


def test_pyflakes_lines_without_a_code():
    found = parse.failures(["tests/test_verify_binary.py:70:49: undefined name 'VERCODE'",
                            "src/a.py:3:1: 'os' imported but unused",
                            "/usr/lib/python3/x.py:3:1: undefined name 'y'"])
    assert places(found) == [("pyflakes", "", "tests/test_verify_binary.py", 70),
                             ("pyflakes", "", "src/a.py", 3)]


def test_ruff_format_diff_names_each_file():
    found = parse.failures(["+ ruff format httpx tests --diff", "--- tests/test_auth_core.py",
                            "+++ tests/test_auth_core.py", "@@ -1,3 +1,3 @@", "-x = ( 1 )", "+x = 1",
                            "--- tests/test_auth_digest.py", "+++ tests/test_auth_digest.py",
                            "##[error]Process completed with exit code 1."])
    assert places(found) == [("ruff-format", "", "tests/test_auth_core.py", 0),
                             ("ruff-format", "", "tests/test_auth_digest.py", 0)]


def test_a_diff_without_a_formatter_is_no_failure():
    assert parse.failures(["--- a.py", "+++ a.py", "@@ -1 +1 @@"]) == []


def test_coverage_py_fail_under_names_the_file_and_first_missing_line():
    found = parse.failures(["+ coverage report --show-missing --skip-covered --fail-under=100",
                            "Name                 Stmts   Miss  Cover   Missing",
                            "--------------------------------------------------",
                            "httpx/_urlparse.py     195      1    99%   251",
                            "httpx/_models.py       300      2  98.5%   12-14, 20",
                            "--------------------------------------------------",
                            "TOTAL                 7696      1    99%",
                            "Coverage failure: total of 99 is less than fail-under=100"])
    assert places(found) == [("coverage", "httpx/_urlparse.py", "httpx/_urlparse.py", 251),
                             ("coverage", "httpx/_models.py", "httpx/_models.py", 12)]


# ------------------------------------------------------------------ Go

GOTESTSUM = [
    "✖  internal/dependencyfirewall/pm (1m25.926s) (coverage: 90.9% of statements)",
    "=== Failed",
    "=== FAIL: internal/dependencyfirewall/pm TestPnpm/a_failing_pnpm (0.00s)",
    "    testing.go:1867: race detected during execution of test",
    "==================",
    "WARNING: DATA RACE",
    "Goroutine 2695 (running) created at:",
    "  gitlab.com/gitlab-org/cli/internal/dependencyfirewall/pm.TestPnpm()",
    "      /builds/gitlab-org/cli/internal/dependencyfirewall/pm/upstreampnpm_test.go:134 +0x1bf1",
    "==================",
    "=== FAIL: internal/dependencyfirewall/pm TestPnpm (0.00s)",
    "=== FAIL: cmd/glab Test_send/sub (0.01s)",
    "    telemetry_test.go:206: ",
    "        \tError Trace:\t/builds/gitlab-org/cli/cmd/glab/telemetry_test.go:206",
    "        \tError:      \tNot equal: ",
    "        \t            \texpected: 1",
    "=== FAIL: cmd/glab Test_send (0.02s)",
    "--- PASS: TestOther (0.00s)",
    "DONE 33 tests, 3 failures in 13.279s",
]


def test_gotestsum_failures_by_top_level_test_with_their_place():
    found = parse.failures(GOTESTSUM)
    assert places(found) == [
        ("go", "TestPnpm", "internal/dependencyfirewall/pm/upstreampnpm_test.go", 134),
        ("go", "Test_send", "cmd/glab/telemetry_test.go", 206)]
    assert found[0]["message"] == "race detected during execution of test"
    assert found[1]["message"].startswith("Not equal:")


def test_gotestsum_message_follows_testify_error_onto_its_next_line():
    found = parse.failures(["=== FAIL: internal/pub TestDraft_Integration (0.62s)",
                            "    pub_integration_test.go:45: ",
                            "        \tError Trace:\t/builds/g/cli/internal/pub/pub_integration_test.go:45",
                            "        \tError:      \tReceived unexpected error:",
                            "        \t            \tPOST https://gitlab.com/api/v4/x: 400 {message: Branch "
                            "already exists}",
                            "        \tTest:       \tTestDraft_Integration"])
    assert places(found) == [("go", "TestDraft_Integration", "internal/pub/pub_integration_test.go", 45)]
    assert found[0]["message"] == ("Received unexpected error: POST https://gitlab.com/api/v4/x: 400 "
                                   "{message: Branch already exists}")


def test_go_panic_outside_a_test_is_placed_at_the_first_frame_of_the_checkout():
    found = parse.failures(["go run ./cmd/gen-docs/docs.go",
                            "panic: runtime error: invalid memory address or nil pointer dereference",
                            "[signal SIGSEGV: segmentation violation code=0x1 addr=0x20 pc=0x1975be4]",
                            "goroutine 1 [running]:",
                            "runtime.panicmem()", "\t/usr/local/go/src/runtime/panic.go:262 +0x3c",
                            "gitlab.com/gitlab-org/cli/internal/minder.inAgent({0x0, 0x0})",
                            "\t/builds/gitlab-org/cli/internal/minder/governance.go:32 +0x64",
                            "exit status 2"])
    assert places(found) == [("go", "panic", "internal/minder/governance.go", 32)]
    assert found[0]["message"] == "panic: runtime error: invalid memory address or nil pointer dereference"


def test_golangci_lint_and_go_build_errors():
    found = parse.failures(["internal/token/completions.go:35:38: Function `Apply` should pass the context "
                            "parameter (contextcheck)",
                            "./cmd/x/main.go:12:2: undefined: foo"])
    assert places(found) == [("golangci-lint", "contextcheck", "internal/token/completions.go", 35),
                             ("go", "build", "cmd/x/main.go", 12)]


def test_rumdl_markdown_rule_in_brackets():
    found = parse.failures(["docs/source/a/_index.md:42:13: [MD057] Relative link 'login.md' does not exist"])
    assert places(found) == [("markdownlint", "MD057", "docs/source/a/_index.md", 42)]


def test_commitlint_problems_of_a_commit_message():
    found = parse.failures(["$ node scripts/commit-lint/lint.mjs",
                            "  input: 8c2e6499 Added the plan approval config",
                            "  ✖  type may not be empty",
                            "  ✖  subject may not be empty [subject-empty]",
                            "  ✖   found 2 problems, 0 warnings"])
    assert [(f["framework"], f["test"], f["message"]) for f in found] == [
        ("commitlint", "type may not be empty", "type may not be empty"),
        ("commitlint", "subject-empty", "subject may not be empty")]
    # Two problems without a rule's name are two failures; the summary line is none.
    found = parse.commitlint(["input: x", "  ✖  type may not be empty", "  ✖  subject may not be empty",
                              "  ✖   found 2 problems, 0 warnings"])
    assert [f["message"] for f in found] == ["type may not be empty", "subject may not be empty"]


# ------------------------------------------------------------------ Rust

def test_rustc_clippy_and_rustdoc_errors_with_their_place():
    found = parse.failures([
        "error: unresolved link to `Body::size_hint`", "  --> axum-core/src/body.rs:70:63", "   |",
        "error[E0599]: no method named `into_data_stream` found for struct `Body`",
        "   --> stream-to-file/src/main.rs:56:52",
        "note: the method is available on trait `BodyExt`",
        "   --> /home/runner/.cargo/registry/src/index.crates.io-1949cf8c6b5b557f/x/src/lib.rs:147:1",
        "    error: Undefined Behavior: nested in an advisory", "       --> src/ptr.rs:170:18",
        "warning: unused dependency `axum-extra`", "  --> simple-router-wasm/Cargo.toml:16:1",
        "error: could not compile `axum-core` (lib) due to 2 previous errors"])
    assert places(found) == [("rustc", "", "axum-core/src/body.rs", 70),
                             ("rustc", "E0599", "stream-to-file/src/main.rs", 56)]
    assert found[0]["message"] == "unresolved link to `Body::size_hint`"


def test_cargo_errors_without_a_place():
    found = parse.failures([
        "error: Dependencies for axum are not sorted",
        "error: cannot update the lock file /home/runner/work/axum/axum/Cargo.lock because --locked was "
        "passed to prevent this",
        "error: failed to run custom build command for `openssl-sys v0.9.24`",
        "error: test failed, to rerun pass `-p axum-extra --lib`"])
    assert [(f["framework"], f["test"], f["file"], f["message"]) for f in found] == [
        ("cargo-sort", "axum", "", "Dependencies for axum are not sorted"),
        ("cargo", "--locked", "Cargo.lock",
         "cannot update the lock file /home/runner/work/axum/axum/Cargo.lock because --locked was passed to "
         "prevent this"),
        ("cargo", "openssl-sys v0.9.24", "", "failed to run custom build command for `openssl-sys v0.9.24`")]


def test_cargo_deny_findings():
    found = parse.failures(["error[unsound]: Unsoundness in `Error::downcast_mut()`",
                            "  ┌─ /github/workspace/Cargo.lock:9:1", "  │",
                            "error[duplicate]: found 2 duplicate entries for crate 'base64'",
                            "   ┌─ /github/workspace/Cargo.lock:16:1",
                            "advisories FAILED"])
    assert places(found) == [("cargo-deny", "unsound", "Cargo.lock", 9),
                             ("cargo-deny", "duplicate", "Cargo.lock", 16)]


def test_cargo_test_panic_with_a_thread_id_goes_to_its_test():
    found = parse.failures(["test a::b::non_ascii ... FAILED",
                            "thread 'a::b::non_ascii' (7248) panicked at axum-extra/src/a.rs:134:9:",
                            "assertion `left == right` failed"])
    assert places(found) == [("cargo", "a::b::non_ascii", "axum-extra/src/a.rs", 134)]


# ------------------------------------------------------------------ JavaScript

ESBUILD = ["Plugin[typescript]",
           " plugins/typescript.mjs........✘ [ERROR] Could not resolve \"path\" [plugin strip-node-protocol]",
           "",
           "    node_modules/@typescript-eslint/typescript-estree/dist/x.js:41:39:",
           "      41 │ import y from \"node:path\";",
           "Error: Build failed with 1 error:"]


def test_esbuild_errors_with_their_place():
    found = parse.failures(ESBUILD)
    file = "node_modules/@typescript-eslint/typescript-estree/dist/x.js"
    assert places(found) == [("esbuild", "", file, 41)]
    assert found[0]["message"] == "Could not resolve \"path\" [plugin strip-node-protocol]"


def test_a_build_error_in_a_dependency_on_a_dependency_branch_is_dependency():
    failures = [{**f, "job": "Build"} for f in parse.failures(ESBUILD)]
    verdict = classify.classify({"failures": failures, "branch": "renovate/typescript-eslint",
                                 "jobs": [{"name": "Build", "conclusion": "failure"}]})
    assert verdict["kind"] == "dependency"
    assert verdict["detail"]["package"] == "@typescript-eslint/typescript-estree"
    # The same error on a branch that changes the project's own code is the project's to fix.
    assert classify.classify({"failures": failures, "branch": "fix/build"})["kind"] == "code"


# ------------------------------------------------------------------ kinds

def test_a_test_that_got_a_transient_error_from_a_live_service_is_likely_flaky():
    def failures(status):
        return [{"framework": "go", "kind": "tests", "test": "TestDraft_Integration", "file": "a_test.go",
                 "line": 45, "message": "Received unexpected error: POST https://gitlab.com/api/v4/projects/x/"
                                        f"repository/branches: {status}"}]
    for status in ("503 Service Unavailable", "502 Bad Gateway", "409 Conflict", "429 Too Many Requests",
                   "408 Request Timeout"):
        verdict = classify.classify({"failures": failures(status)})
        assert (verdict["kind"], verdict["confidence"]) == ("flaky", "low"), status
    # A bad request, a missing token or a wrong path is usually the project's own bug: never flaky.
    for status in ("400 {message: Branch already exists}", "401 Unauthorized", "404 Not Found",
                   "422 Unprocessable Entity"):
        assert classify.classify({"failures": failures(status)})["kind"] != "flaky", status
    local = [{**failures("500")[0], "message": "POST http://127.0.0.1:8080/api: 500 Internal Server Error"}]
    assert classify.classify({"failures": local})["kind"] == "code"


def test_a_copilot_job_with_nothing_found_is_setup():
    reviewer = [{"name": "copilot-pull-request-reviewer", "conclusion": "failure"}]
    verdict = classify.classify({"failures": [], "event": "dynamic", "jobs": reviewer})
    assert verdict["kind"] == "setup"
    # CodeQL's default setup is a dynamic run too, but no Copilot job: nothing says why it failed.
    codeql = [{"name": "Analyze (javascript)", "conclusion": "failure"}]
    assert classify.classify({"failures": [], "event": "dynamic", "jobs": codeql})["kind"] == "unknown"
    assert classify.classify({"failures": [], "event": "push",
                              "jobs": [{"name": "copilot", "conclusion": "failure"}]})["kind"] == "unknown"


def test_a_matrix_value_that_names_a_part_of_the_project_is_no_matrix_failure():
    failures = [{"framework": "rustc", "kind": "build", "test": "", "file": "kv/src/main.rs", "line": 155,
                 "message": "the `Err`-variant returned from this function is very large",
                 "job": "check (examples)"}]
    jobs = [{"name": "check (examples)", "conclusion": "failure"},
            {"name": "check (.)", "conclusion": "success"}]
    assert classify.classify({"failures": failures, "jobs": jobs})["kind"] == "code"
    on_windows = [{**failures[0], "job": "test (windows-latest)"}]
    jobs = [{"name": "test (windows-latest)", "conclusion": "failure"},
            {"name": "test (ubuntu-latest)", "conclusion": "success"}]
    assert classify.classify({"failures": on_windows, "jobs": jobs})["kind"] == "matrix"
