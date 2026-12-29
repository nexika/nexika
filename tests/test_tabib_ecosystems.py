"""tabib reads the ecosystems of the second unseen set (#472): Maven's javac errors and Surefire, Gradle's
test and task failures and spotless, Kotlin's compiler, Ruby's minitest and native gem builds, PHP's parse
errors, PHPUnit and PHPStan, gcc and clang errors (with -Werror), configure, a job that prints a git diff,
and the infrastructure these runs hit: HTTP 429, a runner's clock, GitLab's time limit and a cut-off git
clone. A matrix value is the place of a failure only where it fails, on an axis of environments."""
from __future__ import annotations

import sys

from conftest import PLUGINS

TABIB_ROOT = PLUGINS / "tabib"
if str(TABIB_ROOT) not in sys.path:
    sys.path.insert(0, str(TABIB_ROOT))

from tabib import classify, parse  # noqa: E402


def gh_log(job: str, lines: list[str]) -> str:
    return "\n".join(f"{job}\tUNKNOWN STEP\t2026-12-28T21:30:57.2670429Z {line}" for line in lines)


def gl_log(job: str, lines: list[str]) -> str:
    return "\n".join(f"{job}\tbuild\t2026-12-14T01:32:13.333359Z 00O {line}" for line in lines)


def read(text: str, job: str) -> dict:
    return parse.read_log(text)[job]


def places(failures: list[dict]) -> list[tuple]:
    return [(f["framework"], f["test"], f["file"], f["line"]) for f in failures]


def kind(job: str, found: dict, **facts) -> str:
    failures = [{**f, "job": job} for f in found["failures"]]
    return classify.classify({"failures": failures, "signals": found["signals"], **facts})["kind"]


# ------------------------------------------------------------------ Java and Kotlin

def test_maven_javac_error_at_its_place_relative_to_the_checkout():
    found = read(gh_log("build", [
        "[ERROR] COMPILATION ERROR : ",
        "[ERROR] /home/runner/work/gson/gson/gson/src/main/java/com/google/gson/internal/bind/"
        "MapTypeAdapterFactory.java:[324,41] Illegal static declaration in inner class Adapter",
        "  modifier 'static' is only allowed in constant variable declarations",
        "[INFO] 1 error",
        "[ERROR] Failed to execute goal org.apache.maven.plugins:maven-compiler-plugin:3.16.0:compile "
        "(default-compile) on project gson: Compilation failure",
        "[ERROR] /home/runner/work/gson/gson/gson/src/main/java/com/google/gson/internal/bind/"
        "MapTypeAdapterFactory.java:[324,41] Illegal static declaration in inner class Adapter",
        "[WARNING] /home/runner/work/gson/gson/gson/src/main/java/com/google/gson/Gson.java:[10,5] "
        "deprecated"]),
        "build")
    assert places(found["failures"]) == [
        ("javac", "", "gson/src/main/java/com/google/gson/internal/bind/MapTypeAdapterFactory.java", 324)]
    assert found["failures"][0]["message"] == "Illegal static declaration in inner class Adapter"
    assert kind("build", found) == "code"


def test_oss_fuzz_source_folder_is_the_checkout():
    found = read(gh_log("Fuzzing", [
        "[ERROR] "
        "/src/gson/gson/src/main/java/com/google/gson/internal/bind/MapTypeAdapterFactory.java:[324,41] "
        "Illegal static declaration"]), "Fuzzing")
    assert places(found["failures"]) == [
        ("javac", "", "gson/src/main/java/com/google/gson/internal/bind/MapTypeAdapterFactory.java", 324)]


def test_javac_and_kotlin_compiler_errors_outside_maven():
    found = read(gh_log("jvm", [
        "/home/runner/work/app/app/core/src/main/java/a/B.java:12: error: cannot find symbol",
        "e: file:///home/runner/work/app/app/core/src/main/kotlin/a/C.kt:7:5 Unresolved reference 'x'.",
        "w: file:///home/runner/work/app/app/core/src/main/kotlin/a/D.kt:9:5 'f' is deprecated.",
        "[ERROR] /home/runner/work/app/app/core/src/main/kotlin/a/E.kt: (3, 1) Expecting a top level "
        "declaration"]),
        "jvm")
    assert places(found["failures"]) == [
        ("javac", "", "core/src/main/java/a/B.java", 12),
        ("kotlinc", "", "core/src/main/kotlin/a/C.kt", 7),
        ("kotlinc", "", "core/src/main/kotlin/a/E.kt", 3)]


def test_gradle_test_failures_placed_at_the_frame_of_their_class():
    found = read(gh_log("jvm (17)", [
        "Http2Test[jvm] > truncatedDataPaddingIsNotReported()[jvm] FAILED",
        "    org.opentest4j.AssertionFailedError: expected:<[]0> but was:<[4]0>",
        "        at app//org.junit.jupiter.api.AssertionUtils.fail(AssertionUtils.java:55)",
        "        at "
        "app//okhttp3.internal.http2.Http2Test.truncatedDataPaddingIsNotReported(Http2Test.kt:578)",
        "",
        "MockWebServerRuleTest > statementStartsAndStops FAILED",
        "    java.lang.AssertionError: Gave up waiting for queue to shut down",
        "        at mockwebserver3.MockWebServer.close(MockWebServer.kt:406)",
        "        at "
        "mockwebserver3.junit4.MockWebServerRuleTest.statementStartsAndStops(MockWebServerRuleTest.kt:45)",
        "EventListenerTest[jvm] > [3] Relay[jvm] > successfulCallEventSequenceForEnqueue()[jvm] FAILED",
        "    java.lang.AssertionError: uncaught exception thrown during test",
        "        at okhttp3.OkHttpClientTestRule.afterEach(OkHttpClientTestRule.kt:287)",
        " FakeNetworkTest > connect fails because client is closed() FAILED",
        "     org.opentest4j.AssertionFailedError: expected to be between:<200ms> and <350ms>",
        "         at app//okhttp3.sockets.FakeNetworkTest.connect fails because client is "
        "closed(FakeNetworkTest.kt:194)",
        "3821 tests completed, 4 failed, 179 skipped",
        "> Task :okhttp:allTests FAILED"]), "jvm (17)")
    assert places(found["failures"]) == [
        ("junit", "Http2Test > truncatedDataPaddingIsNotReported()", "okhttp3/internal/http2/Http2Test.kt",
         578),
        ("junit", "MockWebServerRuleTest > statementStartsAndStops",
         "mockwebserver3/junit4/MockWebServerRuleTest.kt", 45),
        ("junit", "EventListenerTest > [3] Relay > successfulCallEventSequenceForEnqueue()", "", 0),
        ("junit", "FakeNetworkTest > connect fails because client is closed()",
         "okhttp3/sockets/FakeNetworkTest.kt", 194)]
    assert found["failures"][0]["message"] == \
        "org.opentest4j.AssertionFailedError: expected:<[]0> but was:<[4]0>"


def test_surefire_failures_with_their_place():
    found = read(gh_log("build", [
        "[ERROR] Tests run: 3, Failures: 1, Errors: 1, Skipped: 0, Time elapsed: 0.05 s <<< FAILURE! -- in "
        "com.google.gson.FooTest",
        "[ERROR] com.google.gson.FooTest.testBar -- Time elapsed: 0.01 s <<< FAILURE!",
        "org.opentest4j.AssertionFailedError: expected: <1> but was: <2>",
        "\tat org.junit.jupiter.api.AssertionUtils.fail(AssertionUtils.java:55)",
        "\tat com.google.gson.FooTest.testBar(FooTest.java:42)",
        "",
        "[ERROR] testBaz(com.google.gson.BazTest)  Time elapsed: 0.002 sec  <<< ERROR!",
        "java.lang.NullPointerException",
        "\tat com.google.gson.BazTest.testBaz(BazTest.java:17)",
        "[ERROR] Failures: ",
        "[ERROR]   FooTest.testBar:42 expected: <1> but was: <2>",
        "[ERROR] Errors: ",
        "[ERROR]   BazTest.testBaz:17 » NullPointer"]), "build")
    assert places(found["failures"]) == [
        ("surefire", "FooTest.testBar", "com/google/gson/FooTest.java", 42),
        ("surefire", "BazTest.testBaz", "com/google/gson/BazTest.java", 17)]


def test_surefire_summary_alone_names_the_tests():
    found = read(gh_log("build", [
        "[ERROR] Failures: ",
        "[ERROR]   FooTest.testBar:42 expected: <1> but was: <2>",
        "[ERROR]   FooTest>BaseTest.testInherited:9 boom",
        "[INFO] ",
        "[ERROR] Tests run: 10, Failures: 2, Errors: 0, Skipped: 0"]), "build")
    assert [(f["test"], f["line"]) for f in found["failures"]] == [("FooTest.testBar", 42),
                                                                    ("FooTest.testInherited", 9)]


def test_spotless_violations_name_the_files():
    found = read(gh_log("checks", [
        "> Task :mockwebserver3:spotlessKotlinCheck FAILED",
        "FAILURE: Build failed with an exception.",
        "* What went wrong:",
        "Execution failed for task ':mockwebserver3:spotlessKotlinCheck'.",
        "> The following files had format violations:",
        "      src/main/kotlin/mockwebserver3/MockWebServer.kt",
        "          @@ -436,7 +436,7 @@",
        "          ·····}",
        "          ",
        "          ·····override·fun·close()·{",
        "          -······closeQuietly()",
        "          +······closeQuietly(",
        "  Run './gradlew :mockwebserver3:spotlessApply' to fix these violations."]), "checks")
    assert places(found["failures"]) == [
        ("spotless", ":mockwebserver3:spotlessKotlinCheck", "src/main/kotlin/mockwebserver3/MockWebServer.kt",
         439)]


def test_a_failed_gradle_task_is_the_failure_when_nothing_else_is_read():
    found = read(gh_log("checks", ["> Task :app:apiCheck FAILED", "BUILD FAILED in 1m 28s"]), "checks")
    assert places(found["failures"]) == [("gradle", ":app:apiCheck", "", 0)]
    assert kind("checks", found) == "code"


def test_a_gradle_download_refused_with_429_is_infrastructure():
    found = read(gh_log("jvm (21)", [
        "FAILURE: Build failed with an exception.",
        "* What went wrong:",
        "Error while saving task graph",
        "   > Could not resolve org.robolectric:android-all-instrumented:16-robolectric-13921718-i7.",
        "               > Received status code 429 from server: Too Many Requests",
        "BUILD FAILED in 24s"]), "jvm (21)")
    assert found["failures"] == []
    assert [s["kind"] for s in found["signals"]] == ["rate_limit"]
    assert kind("jvm (21)", found) == "infra"


def test_a_test_failure_with_jobs_that_hit_the_time_limit_is_the_tests():
    """okhttp's hang: one job names the test, the others ran out of time. The test is the failure."""
    text = "\n".join([
        gh_log("testwindows", ["MockWebServerRuleTest > statementStartsAndStops FAILED",
                               "    java.lang.AssertionError: Gave up waiting for queue to shut down",
                               "        at "
                               "mockwebserver3.junit4.MockWebServerRuleTest.statementStartsAndStops("
                               "MockWebServerRuleTest.kt:45)"]),
        gh_log("jvm (8)", ["The job has exceeded the maximum execution time of 6h0m0s"])])
    log = parse.read_log(text)
    failures = [{**f, "job": job} for job, found in log.items() for f in found["failures"]]
    signals = [s for found in log.values() for s in found["signals"]]
    assert classify.classify({"failures": failures, "signals": signals})["kind"] == "code"


# ------------------------------------------------------------------ Ruby

def test_minitest_failures_and_errors_with_their_place():
    found = read(gh_log("3.4", [
        "  1) Failure:",
        "CommonMarkerTest#test_renders_markdown_files_in_views_path_0 [test/markdown_test.rb:51]:",
        "--- expected",
        "+++ actual",
        "CompileTest#test_does_not_compile_Foo_0 "
        "[/home/runner/work/sinatra/sinatra/test/compile_test.rb:24]:",
        "Mustermann::CompileError expected but nothing was raised.",
        "  2) Error:",
        "RoutingTest#test_params:",
        "NoMethodError: undefined method 'x' for nil",
        "    /home/runner/work/sinatra/sinatra/lib/sinatra/base.rb:10:in 'route'",
        "    test/routing_test.rb:33:in 'block in <class:RoutingTest>'",
        "3 runs, 3 assertions, 2 failures, 1 errors, 0 skips"]), "3.4")
    assert places(found["failures"]) == [
        ("minitest", "CommonMarkerTest#test_renders_markdown_files_in_views_path_0", "test/markdown_test.rb",
         51),
        ("minitest", "CompileTest#test_does_not_compile_Foo_0", "test/compile_test.rb", 24),
        ("minitest", "RoutingTest#test_params", "test/routing_test.rb", 33)]
    assert found["failures"][1]["message"] == "Mustermann::CompileError expected but nothing was raised."
    assert found["failures"][2]["message"] == "NoMethodError: undefined method 'x' for nil"


def test_a_native_gem_that_does_not_build_is_a_dependency():
    found = read(gh_log("3.1", [
        "error: failed to run custom build command for `onig_sys v69.8.1`",
        "Gem::Ext::BuildError: ERROR: Failed to build gem native extension.",
        "An error occurred while installing commonmarker (2.0.2), and Bundler cannot continue.",
        "##[error]The process '/opt/hostedtoolcache/Ruby/3.1.7/x64/bin/bundle' failed with exit code "
        "5"]), "3.1")
    assert "dependency" in [s["kind"] for s in found["signals"]]
    assert kind("3.1", found) == "dependency"


# ------------------------------------------------------------------ PHP

def test_php_parse_errors_at_their_place():
    found = read(gh_log("CI (7.2)", [
        "PHP Parse error:  syntax error, unexpected 'array' (T_ARRAY), expecting function (T_FUNCTION) in "
        "/home/runner/work/composer/composer/tests/Composer/Test/Util/SafeBareRepositoryTest.php on line 27",
        "Parse error: syntax error, unexpected 'array' (T_ARRAY), expecting function (T_FUNCTION) in "
        "/home/runner/work/composer/composer/tests/Composer/Test/Util/SafeBareRepositoryTest.php on line 27",
        "PHP Fatal error:  Uncaught Error: Class \"Foo\" not found in "
        "/home/runner/work/composer/composer/src/A.php:12",
        "Errors parsing tests/Composer/Test/Util/OtherTest.php"]), "CI (7.2)")
    assert places(found["failures"]) == [
        ("php", "", "tests/Composer/Test/Util/SafeBareRepositoryTest.php", 27),
        ("php", "", "src/A.php", 12),
        ("php", "", "tests/Composer/Test/Util/OtherTest.php", 0)]
    assert kind("CI (7.2)", found) == "code"


def test_phpunit_failures_not_the_skipped_tests_after_them():
    found = read(gh_log("CI (8.6)", [
        "There were 2 failures:",
        "",
        "1) Composer\\Test\\Command\\RunScriptCommandTest::testDetectAndPassDevModeToEventAndToDispatching",
        "InputInterface::getOption('timeout'): mixed was not expected to be called more than 3 times.",
        "",
        "/home/runner/work/composer/composer/src/Composer/Command/RunScriptCommand.php:120",
        "/home/runner/work/composer/composer/tests/Composer/Test/Command/RunScriptCommandTest.php:103",
        "",
        "2) Composer\\Test\\Repository\\PlatformRepositoryTest::testComposerPlatformVersion with data set #0",
        "Failed asserting that false is true.",
        "",
        "/home/runner/work/composer/composer/tests/Composer/Test/Repository/PlatformRepositoryTest.php:1421",
        "",
        "--",
        "",
        "1) Composer\\Test\\Util\\ZipTest::testThrowsExceptionIfZipExtensionIsNotLoaded",
        "The PHP zip extension is loaded.",
        "",
        "/home/runner/work/composer/composer/tests/Composer/Test/Util/ZipTest.php:26",
        "",
        "FAILURES!",
        "Tests: 4416, Assertions: 9926, Failures: 2, Skipped: 1."]), "CI (8.6)")
    assert places(found["failures"]) == [
        ("phpunit",
         "Composer\\Test\\Command\\RunScriptCommandTest::testDetectAndPassDevModeToEventAndToDispatching",
         "tests/Composer/Test/Command/RunScriptCommandTest.php", 103),
        ("phpunit", "Composer\\Test\\Repository\\PlatformRepositoryTest::testComposerPlatformVersion",
         "tests/Composer/Test/Repository/PlatformRepositoryTest.php", 1421)]


def test_phpstan_table_names_file_and_line():
    found = read(gh_log("PHPStan", [
        "##[error]Parameter #1 $installPaths of method generateInstalledVersions() expects array, "
        "array given.",
        " ------ -------------------------------------------------------- ",
        "  Line   src/Composer/Repository/FilesystemRepository.php                       ",
        " ------ -------------------------------------------------------- ",
        "  181    Parameter #1 $installPaths of method generateInstalledVersions() expects array, "
        "array given.",
        "         🪪  argument.type",
        " ------ -------------------------------------------------------- ",
        "  Line   src/Composer/Util/Git.php",
        " ------ -------------------------------------------------------- ",
        " ------ -------------------------------------------------------- ",
        " [ERROR] Found 2 errors"]), "PHPStan")
    assert places(found["failures"]) == [
        ("phpstan", "", "src/Composer/Repository/FilesystemRepository.php", 181),
        ("phpstan", "", "src/Composer/Util/Git.php", 0)]


def test_phpstan_worker_crash_is_no_finding():
    found = read(gh_log("PHPStan", [
        "##[error]Child process error (exit code 135): Bus error (core dumped)",
        "     Error                                                         ",
        "     Child process error (exit code 135): Bus error (core dumped)  ",
        " [ERROR] Found 1 error"]), "PHPStan")
    assert found["failures"] == []


def test_composer_download_refused_with_429_is_infrastructure():
    found = read(gh_log("Autoloader", [
        "##[error]The "
        "\"https://codeload.github.com/symfony/deprecation-contracts/legacy.zip/605389f2\" file could "
        "not be downloaded (HTTP/2 429 )"]), "Autoloader")
    assert [s["kind"] for s in found["signals"]] == ["rate_limit"]
    assert kind("Autoloader", found) == "infra"


# ------------------------------------------------------------------ C and C++

def test_gcc_errors_with_werror_relative_to_the_checkout():
    found = read(gh_log("g++-11", [
        "In file included from /home/runner/work/fmt/fmt/include/fmt/format.h:41,",
        "/home/runner/work/fmt/fmt/include/fmt/core.h: In member function 'void set_fill_size(size_t)':",
        "/home/runner/work/fmt/fmt/include/fmt/core.h:761:42: error: useless cast to type 'unsigned int' "
        "[-Werror=useless-cast]",
        "/home/runner/work/fmt/fmt/include/fmt/format.h:2433:24: warning: useless cast [-Wuseless-cast]",
        "/usr/include/c++/11/bits/stl_vector.h:12:3: error: in a system header",
        "cargo:warning=oniguruma/src/regparse.c:588:5: error: initialization of 'int' from 'void *'",
        "src/os.cc:44:1: fatal error: unistd.h: No such file or directory",
        "C:\\a\\fmt\\fmt\\src\\format.cc(12,5): error C2065: 'x': undeclared identifier",
        "cc1plus: all warnings being treated as errors"]), "g++-11")
    assert places(found["failures"]) == [
        ("cc", "-Werror=useless-cast", "include/fmt/core.h", 761),
        ("cc", "", "src/os.cc", 44),
        ("msvc", "C2065", "src/format.cc", 12)]


def test_configure_error_is_a_build_failure_but_a_wrong_clock_is_the_runner():
    found = read(gl_log("build", ["checking for nettle... no",
                                  "configure: error: Libnettle 3.10 was not found."]), "build")
    assert places(found["failures"]) == [("configure", "configure", "", 0)]
    clock = read(gl_log("build", ["checking whether build environment is sane... no",
                                  "configure: error: newly created file is older than distributed files!",
                                  "Check your system clock"]), "build")
    assert clock["failures"] == []
    assert [s["kind"] for s in clock["signals"]] == ["runner"]
    assert kind("build", clock) == "infra"


def test_a_job_that_prints_a_git_diff_and_fails_names_each_file_at_its_first_change():
    found = read(gl_log("commit-check", [
        "-\t\t\tret = gnutls_idna_map((const char *)san->data, san->size,",
        "@@ -119,8 +119,8 @@ int _gnutls_alt_name_assign_virt_type(struct name_st *name, unsigned type,",
        "diff --git a/lib/x509/x509_ext.c b/lib/x509/x509_ext.c",
        "index 3ad80e969..ba5e5459c 100644",
        "--- a/lib/x509/x509_ext.c",
        "+++ b/lib/x509/x509_ext.c",
        "@@ -126,7 +126,8 @@ int gnutls_subject_alt_names_get(gnutls_subject_alt_names_t sans,",
        " * copy the strings. It expects all the provided input to be already",
        " * allocated by gnutls. */",
        " static int subject_alt_names_set(struct name_st **names, unsigned int *size,",
        "-\t\t\t\t unsigned int san_type, const gnutls_datum_t *san,",
        "+\t\t\t\t unsigned int san_type,",
        "ERROR: Job failed: exit code 1"]), "commit-check")
    assert places(found["failures"]) == [("git-diff", "", "lib/x509/x509_ext.c", 129)]
    assert kind("commit-check", found) == "code"


# ------------------------------------------------------------------ infrastructure

def test_gitlab_time_limit_is_a_timeout():
    found = read(gl_log("test", ["FAIL: test-hash-large.sh",
                                 "ERROR: Job failed: execution took longer than 30m0s seconds"]), "test")
    assert [s["kind"] for s in found["signals"]] == ["timeout"]
    assert kind("test", found) == "infra"


def test_a_git_clone_cut_off_is_the_network():
    found = read(gl_log("rocky8-test", [
        "fetch-pack: unexpected disconnect while reading sideband packet",
        "fatal: early EOF",
        "fatal: fetch-pack: invalid index-pack output",
        "ERROR: Job failed: exit code 128"]), "rocky8-test")
    assert [s["kind"] for s in found["signals"]] == ["network"]
    assert kind("rocky8-test", found) == "infra"


# ------------------------------------------------------------------ matrix

def test_a_value_on_an_axis_whose_passing_values_name_no_environment_is_no_matrix_failure():
    """CodeQL's 'Analyze (java)' failed and 'Analyze (actions)' passed: the axis is what it analyses."""
    jobs = [{"name": "Analyze (java)", "conclusion": "failure"},
            {"name": "Analyze (actions)", "conclusion": "success"}]
    failures = [{"framework": "javac", "kind": "build", "test": "", "file": "a/B.java", "line": 3,
                 "message": "x", "job": "Analyze (java)"}]
    assert classify.classify({"failures": failures, "jobs": jobs})["kind"] == "code"
    jobs = [{"name": "test (3.10)", "conclusion": "failure"},
            {"name": "test (3.11)", "conclusion": "success"}]
    failures = [{**failures[0], "job": "test (3.10)"}]
    assert classify.classify({"failures": failures, "jobs": jobs})["kind"] == "matrix"


def test_failures_read_in_another_job_are_not_where_the_matrix_value_failed():
    """jvm (21) failed on a download and openjdklatest on a test: '21' is not where the test failed."""
    jobs = [{"name": "jvm (21)", "conclusion": "failure"}, {"name": "jvm (17)", "conclusion": "success"},
            {"name": "openjdklatest", "conclusion": "failure"}]
    failures = [{"framework": "junit", "kind": "tests", "test": "TrailersTest > t()", "file": "", "line": 0,
                 "message": "Broken pipe", "job": "openjdklatest"}]
    assert classify.classify({"failures": failures, "jobs": jobs})["kind"] == "code"


def test_a_diff_in_a_github_step_that_does_not_check_it_is_still_no_failure():
    lines = ["##[group]Run ./check.sh", "./check.sh", "##[endgroup]", "diff --git a/x.json b/x.json",
             "--- a/x.json", "+++ b/x.json", "@@ -1,3 +1,3 @@", " {", "-  \"a\": 1", "+  \"a\": 2",
             "##[error]Process completed with exit code 1."]
    assert read(gh_log("lint", lines), "lint")["failures"] == []
