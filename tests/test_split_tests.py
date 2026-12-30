import os
import re
import subprocess
import sys

import pytest

import split_tests

WORKFLOW = os.path.join(split_tests.ROOT, ".github", "workflows", "tests.yml")
PARTS = 4


def split(root):
    return [split_tests.files_of_part(root, part, PARTS) for part in range(1, PARTS + 1)]


def add_file(folder, name):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text("")


def test_every_test_file_is_in_exactly_one_part():
    in_parts = [path for part in split(split_tests.ROOT) for path in part]
    assert sorted(in_parts) == split_tests.test_files(split_tests.ROOT)
    assert len(in_parts) == len(set(in_parts))
    assert "tests/test_split_tests.py" in in_parts


def test_the_files_split_are_the_files_pytest_collects():
    listed = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-qq", "-p", "no:cacheprovider"],
                            cwd=split_tests.ROOT, capture_output=True, text=True, timeout=300)
    assert listed.returncode == 0, listed.stdout[-2000:] + listed.stderr[-2000:]
    collected = {line.rsplit(": ", 1)[0] for line in listed.stdout.splitlines() if re.search(r"\.py: \d+$", line)}
    assert collected and collected <= set(split_tests.test_files(split_tests.ROOT))


def test_a_new_file_joins_one_part_and_moves_no_other(tmp_path):
    for number in range(20):
        add_file(tmp_path / "tests", f"test_old_{number}.py")
    before = split(tmp_path)
    for folder, name in ((tmp_path / "tests", "test_new.py"), (tmp_path / "tests" / "more", "test_deep.py"),
                         (tmp_path / "release", "build_test.py")):
        add_file(folder, name)
    after = split(tmp_path)
    added = [path for part_before, part_after in zip(before, after) for path in part_after if path not in part_before]
    assert sorted(added) == ["release/build_test.py", "tests/more/test_deep.py", "tests/test_new.py"]
    assert all(set(part_before) <= set(part_after) for part_before, part_after in zip(before, after))


def test_helpers_and_installed_packages_are_not_test_files(tmp_path):
    for folder, name in (("tests", "conftest.py"), ("tests", "time_limit.py"), ("venv/lib", "test_theirs.py"), (".hidden", "test_no.py")):
        add_file(tmp_path / folder, name)
    assert split_tests.test_files(tmp_path) == []


def test_the_slowest_files_exist_and_are_spread_over_the_parts():
    assert set(split_tests.SLOWEST_FIRST) <= set(split_tests.test_files(split_tests.ROOT))
    assert len({split_tests.part_of(path, PARTS) for path in split_tests.SLOWEST_FIRST}) == PARTS


@pytest.mark.parametrize("arguments", [[], ["1"], ["0", "4"], ["5", "4"], ["one", "4"]])
def test_a_part_that_does_not_exist_is_refused(arguments, capsys):
    assert split_tests.main(arguments) == 2
    shown = capsys.readouterr()
    assert shown.out == "" and "usage" in shown.err


def test_the_workflow_runs_every_part():
    with open(WORKFLOW, encoding="utf-8") as file:
        workflow = file.read()
    listed = re.search(r"part: \[([\d, ]+)\]", workflow).group(1)
    assert [int(part) for part in listed.split(",")] == list(range(1, PARTS + 1))
    assert f"tests/split_tests.py ${{{{ matrix.part }}}} {PARTS}" in workflow
