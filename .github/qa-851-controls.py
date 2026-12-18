"""One-shot #851 qualification. Copy into RUNNER_TEMP; never land in the PR.

From the root of the disposable Ubuntu candidate, *after* the ordinary build:
    python3 "$RUNNER_TEMP/qa-851-controls.py" --tree "$EXPECTED_TREE"

Each pair is one baseline and one fresh Vitest process with one altered file.
The baseline and mutant select the same cases. A kill requires the exact test,
an AssertionError, and the expected assertion's source location. Nonzero alone
never counts. No build, dependency install, real vendor, or live bench here.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass


@dataclass(frozen=True)
class Control:
    id: str
    test_file: str
    test_name: str
    assertion: str
    failure: str
    changed_file: str
    old: str
    new: str
    companions: tuple[str, ...] = ()


AGY_TRANSPORT = "packages/harness-agy/src/input-transport.test.ts"
QUOTA_COHERENCE = "packages/orchestrator/src/quota-refusal-coherence.test.ts"
BATTERY_TEST = "scripts/lib/real-harness-battery-state.test.mjs"
BATTERY_QA = "scripts/lib/real-harness-battery-state.mjs"
BROWSER_TEST = "scripts/lib/real-harness-browser-probe.test.mjs"

CONTROLS = (
    Control(
        "C1-schema",
        "packages/schema/src/schema.test.ts",
        "survives schema generation as a JSON Schema pattern, not a refinement",
        "expect(pattern).toEqual(expect.any(String));",
        "to deeply equal",
        "packages/schema/generated/ControlSetupJob.schema.json",
        r'                "realpath": \{\n                  "type": "string",\n'
        r'                  "pattern": "(?:[^"\\\r\n]|\\.)*"\n                \},',
        '                "realpath": {\n                  "type": "string"\n                },',
    ),
    Control(
        "C2-registration",
        "packages/workspace/src/thread-tree-purge.test.ts",
        "drops a registration and branch left behind after the directory went",
        "expect(findLiveRegistration(repo, tree.path)).toBeUndefined();",
        "to be undefined",
        "packages/workspace/test-support/worktree-state.ts",
        "return expected.dev === actual.dev && expected.ino === actual.ino;",
        'return (expected.dev === actual.dev && expected.ino === actual.ino) || tree.split("/").at(-1) === path.split("/").at(-1);',
    ),
    Control(
        "C3-agy-transport",
        AGY_TRANSPORT,
        "delivers files to a full run whose prompts it approves, under strict or an ask rule",
        "expect(answerOf(events).files.task).toEqual(fileDigest(oversized));",
        "to deeply equal",
        "packages/harness-agy/src/input-file.ts",
        "    for (const file of files) writeFileSync(join(temp, file.name), file.bytes, { mode: 0o600 });",
        "    for (const file of files) {\n"
        '      const bytes = file === files.at(-1) && file.name.startsWith("task-")\n'
        "        ? file.bytes.subarray(0, -1) : file.bytes;\n"
        "      writeFileSync(join(temp, file.name), bytes, { mode: 0o600 });\n"
        "    }",
    ),
    Control(
        "C4-refusal-window",
        QUOTA_COHERENCE,
        "the pinned refusal, its event and its problem describe the provider block only",
        '    expect(event).toMatchObject({\n      constraint_id: "cooldown",\n      used_ratio: null,\n      resets_at: in2h,',
        "to match object",
        "packages/orchestrator/src/quota-refusal-scope.ts",
        "  return block ? block.resets_at : (breach?.resets_at ?? null);",
        "  return breach?.resets_at ?? block?.resets_at ?? null;",
    ),
    Control(
        "C5-stage-before-commit",
        "packages/cli/src/control-services-thread-patch.test.ts",
        "writes the exact prompt body off the request thread before the turn commits",
        "expect(calls.length).toBe(1);",
        "to be 1",
        "packages/cli/src/thread-turn-services.ts",
        "await threads.stageTurnPrompt?.(id, prompt);",
        "await Promise.race([threads.stageTurnPrompt?.(id, prompt), Promise.resolve(null)]);",
    ),
    Control(
        "C7-scout-row-and-file",
        BATTERY_TEST,
        "deep scan rejects a successful scout row removed with its file",
        '  }\n  expect(checkDeepScan(data)).toEqual({ valid: false, reason: "scout_attempts_mismatch" });',
        "to deeply equal",
        BATTERY_QA,
        '  const succeeded = scouts.filter((row) => row.status === "success");\n'
        '  const omitted = scouts.filter((row) => row.status !== "success");\n'
        '  if (succeeded.length === 0) return invalid("no_successful_scouts");\n'
        '  if (!matchesScoutRows(bundle?.attempts, scouts)) return invalid("scout_attempts_mismatch");',
        '  const succeeded = scouts.filter((row) => row.status === "success" &&\n'
        '    bundle?.attempts?.some((attempt) => attempt.attempt_id === row.attempt_id));\n'
        '  const omitted = scouts.filter((row) => row.status !== "success");\n'
        '  if (succeeded.length === 0) return invalid("no_successful_scouts");\n'
        '  if (!matchesScoutRows(bundle?.attempts, [...succeeded, ...omitted])) return invalid("scout_attempts_mismatch");',
        ("deep scan accepts partial scout delivery with interruption, blocking, denial and a reducer",),
    ),
    Control(
        "browser-attempt",
        BROWSER_TEST,
        "rejects names, closes, failures, prose, commands, foreign servers and uncorrelated results",
        "expect(verdicts).toEqual(Object.fromEntries(Object.keys(cases).map((name) => [name, false])));",
        "to deeply equal",
        "scripts/lib/real-harness-browser-probe.mjs",
        "JSON.stringify([event.harness_id, event.attempt_id, event.session_id, tool.use_id])",
        "JSON.stringify([event.harness_id, event.session_id, tool.use_id])",
        ("accepts a correlated ok Browser result carrying the exact URL and the page value",),
    ),
    Control(
        "apply-unrelated-change",
        BATTERY_TEST,
        "apply branch rejects an unrelated edit beside correct math",
        "expect(check(corrupt)).toBe(false);",
        "to be false",
        BATTERY_QA,
        "    after.tree === result.candidate_tree &&\n",
        "",
    ),
    Control(
        "daemon-load-physical-name",
        "scripts/lib/daemon-load-bench.test.mjs",
        "identifies the instrumented module physically, across symlinked spellings",
        '        sameModulePath(join(linked, "run-projection.ts"), join(real, "run-projection.ts")),\n'
        "      ).toBe(true);",
        "to be true",
        "scripts/lib/daemon-load-bench.mjs",
        "return realpathSync.native(a) === realpathSync.native(b);",
        "return a === b;",
    ),
)


class Unproven(Exception):
    pass


def require(condition, reason):
    if not condition:
        raise Unproven(reason)


def git(*args, env):
    return subprocess.run(
        ["git", *args], env=env, check=True, capture_output=True, timeout=15
    ).stdout


def clean(env):
    require(
        not git("status", "--porcelain=v1", "-z", "--untracked-files=all", env=env),
        "candidate checkout is not clean",
    )


def test_pattern(names):
    # Escape JavaScript regexp metacharacters, not ordinary punctuation/spaces.
    alternatives = "|".join(re.sub(r"([.*+?^${}()|\[\]\\])", r"\\\1", n) for n in names)
    return rf"(?:^|[\s>])(?:{alternatives})$"


def run_vitest(control, report, env):
    argv = [
        "node", "node_modules/vitest/vitest.mjs", "run", control.test_file,
        "--testNamePattern", test_pattern((control.test_name, *control.companions)),
        "--maxWorkers=1", "--reporter=default", "--reporter=json",
        f"--outputFile.json={report}",
    ]
    started = time.monotonic()
    timed_out = False
    with subprocess.Popen(
        argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        start_new_session=True,
    ) as process:
        try:
            log = process.communicate(timeout=45)[0].decode("utf-8", errors="replace")
        except BaseException as error:
            # Only this subprocess's newly created group is ours. Reap before
            # restoring source; no process table search or action on other jobs.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait(timeout=5)
            if not isinstance(error, subprocess.TimeoutExpired):
                raise
            timed_out = True
            log = (error.output or b"").decode("utf-8", errors="replace")
    if timed_out:
        raise Unproven("Vitest process deadline exceeded (45 s)")
    try:
        data = json.loads(report.read_bytes())
    except (OSError, ValueError) as error:
        raise Unproven(f"missing/invalid Vitest JSON; exit={process.returncode}\n{log[-2500:]}") from error
    return process.returncode, data, log, time.monotonic() - started


def assert_lines(contents, anchor):
    needle = anchor.encode()
    require(contents.count(needle) == 1, f"target assertion changed or ambiguous: {anchor!r}")
    start = contents[:contents.index(needle)].count(b"\n") + 1
    return range(start, start + needle.count(b"\n") + 1)


def check_report(control, observation, *, mutated, source_lines):
    code, data, log, seconds = observation
    bad = int(mutated)
    label = "mutant" if mutated else "baseline"
    require(code == bad and data.get("success") is (not mutated), f"{label}: exit={code}\n{log[-2500:]}")
    require(
        not re.search(r"Unhandled (?:Error|Rejection|Exception)|Test timed out|Hook timed out", log),
        f"{label}: runner/hook error, not a qualification\n{log[-2500:]}",
    )
    suites = data.get("testResults", [])
    require(len(suites) == 1 and Path(suites[0]["name"]).resolve() == Path(control.test_file).resolve(),
            f"{label}: did not collect exactly the requested suite")
    expected = {name: "passed" for name in (control.test_name, *control.companions)}
    if mutated:
        expected[control.test_name] = "failed"
    seen = {}
    failures = []
    for result in suites[0].get("assertionResults", []):
        name, status = result.get("title"), result.get("status")
        if name not in expected:
            require(status in {"pending", "skipped", "todo", "disabled"}, f"{label}: extra executed test {name!r}")
            continue
        require(name not in seen and status == expected[name],
                f"{label}: {name!r} reported {status}, expected {expected[name]}\n{log[-2500:]}")
        seen[name] = status
        if status == "failed":
            failures = result.get("failureMessages", [])
    require(seen == expected, f"{label}: missing cases {sorted(expected.keys() - seen.keys())}")
    require(data.get("numFailedTests") == bad and data.get("numPassedTests") == len(expected) - bad,
            f"{label}: test counts do not match the selected cases")
    if mutated:
        require(len(failures) == 1 and control.failure in failures[0],
                f"mutant: target failure did not identify the expected matcher\n{log[-2500:]}")
        # The JSON reporter may emit only the assertion message; its default
        # companion emits the stack. Counts above bind this to the only failure.
        locations = "|".join(map(str, source_lines))
        location = rf"{re.escape(control.test_file)}:(?:{locations}):\d+"
        rendered = failures[0] + "\n" + log
        observed = re.search(location, rendered)
        require("AssertionError:" in rendered and observed,
                f"mutant: expected AssertionError at {control.test_file}:{source_lines.start}\n{log[-2500:]}")
        print(f"{control.id} expected assertion failed at {observed.group(0)}", flush=True)
    print(f"{control.id} {label}: {len(expected)} executed, {bad} target failure(s), {seconds:.2f}s", flush=True)


def run_control(control, root, scratch, env):
    source = root / control.test_file
    target = root / control.changed_file
    file_stat = target.lstat()
    require(target.resolve() == target and stat.S_ISREG(file_stat.st_mode) and file_stat.st_nlink == 1,
            f"not a private regular file: {control.changed_file}")
    original = target.read_bytes()
    require(original == git("show", f"HEAD:{control.changed_file}", env=env),
            f"file bytes differ from candidate: {control.changed_file}")
    old, new = control.old.encode(), control.new.encode()
    if control.id == "C1-schema":
        # The pattern is generated data, not a test-harness constant; remove
        # only its property without duplicating or interpreting the regex.
        matches = list(re.finditer(old, original))
        require(len(matches) == 1, f"generated schema anchor changed: {control.changed_file}")
        hit = matches[0]
        modified = original[:hit.start()] + new + original[hit.end():]
        before_payload = json.loads(original)
        after_payload = json.loads(modified)
        realpath = before_payload["definitions"]["ControlSetupJob"]["properties"]["authorization"][
            "properties"]["executable"]["properties"]["realpath"]
        require(isinstance(realpath.pop("pattern", None), str) and before_payload == after_payload,
                "schema mutation did not remove exactly the executable realpath pattern")
    else:
        require(original.count(old) == 1, f"mutation anchor changed or ambiguous: {control.changed_file}")
        modified = original.replace(old, new, 1)
    assertion_source = source.read_bytes()
    baseline_lines = assert_lines(assertion_source, control.assertion)
    mutant_lines = assert_lines(modified if source == target else assertion_source, control.assertion)

    baseline = run_vitest(control, scratch / (control.id + "-base.json"), env)
    check_report(control, baseline, mutated=False, source_lines=baseline_lines)
    clean(env)
    require(target.read_bytes() == original, f"baseline modified {control.changed_file}")

    try:
        target.write_bytes(modified)
        mutant = run_vitest(control, scratch / (control.id + "-mutant.json"), env)
    finally:
        target.write_bytes(original)
        if target.stat().st_mode != file_stat.st_mode:
            target.chmod(stat.S_IMODE(file_stat.st_mode))
        require(target.read_bytes() == original, f"restoration failed: {control.changed_file}")
    clean(env)
    check_report(control, mutant, mutated=True, source_lines=mutant_lines)


def on_term(signum, _frame):
    raise InterruptedError(f"runner signalled {signum}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tree", required=True, help="exact 40-hex candidate tree, not wrapper tree")
    parser.add_argument("--only", choices=[case.id for case in CONTROLS], help="one diagnostic pair")
    options = parser.parse_args()
    require(sys.platform == "linux" and os.environ.get("GITHUB_ACTIONS") == "true"
            and os.environ.get("RUNNER_OS") == "Linux", "only for an isolated Linux Actions checkout")
    runner_temp = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    require(Path(__file__).resolve().is_relative_to(runner_temp), "copy this script into RUNNER_TEMP first")
    root = Path.cwd().resolve()
    require(not Path(__file__).resolve().is_relative_to(root), "script must be outside candidate checkout")
    require(re.fullmatch(r"[0-9a-f]{40}", options.tree), "--tree must be a full lowercase tree SHA")
    require((root / "node_modules/vitest/vitest.mjs").is_file(), "Vitest missing; run the ordinary CI setup/build first")
    signal.signal(signal.SIGTERM, on_term)
    selected = [case for case in CONTROLS if not options.only or options.only == case.id]
    failures = []
    with tempfile.TemporaryDirectory(prefix="claudexor-851-controls-", dir=runner_temp) as folder:
        scratch = Path(folder)
        home = scratch / "home"
        home.mkdir()
        env = {
            "PATH": os.environ["PATH"], "HOME": str(home), "TMPDIR": str(scratch),
            "XDG_CONFIG_HOME": str(home / "config"), "XDG_CACHE_HOME": str(home / "cache"),
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
            "CI": "true", "NO_COLOR": "1", "LANG": "C.UTF-8", "TZ": "UTC",
        }
        require(Path(os.fsdecode(git("rev-parse", "--show-toplevel", env=env)).rstrip("\n")).resolve() == root,
                "run from the candidate repository root")
        head = git("rev-parse", "HEAD", env=env).decode().strip()
        tree = git("rev-parse", "HEAD^{tree}", env=env).decode().strip()
        require(tree == options.tree, f"wrong candidate tree: {tree}")
        clean(env)
        print(f"candidate {head} tree={tree} controls_sha256={hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}", flush=True)
        for control in selected:
            try:
                run_control(control, root, scratch, env)
            except Unproven as error:
                failures.append(control.id)
                print(f"UNPROVEN {control.id}: {error}", file=sys.stderr, flush=True)
            clean(env)  # Stop the whole sequence on unexpected checkout changes.
            require(git("rev-parse", "HEAD", env=env).decode().strip() == head, "candidate HEAD moved")
        print(f"{len(selected) - len(failures)}/{len(selected)} controls proved; unproven: {', '.join(failures) or 'none'}")
    return 1 if failures else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (Unproven, OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"Controls aborted: {error}")
