import hashlib
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKIPPED_FOLDERS = {"build", "dist", "node_modules", "venv"}
SLOWEST_FIRST = ("tests/test_content_screen.py", "tests/test_stream_holds.py", "tests/test_preview_browser.py",
                 "tests/test_app_keys.py")


def is_test_file(name: str) -> bool:
    return name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))


def test_files(root: str) -> list[str]:
    found = []
    for folder, folders, names in os.walk(root):
        folders[:] = [name for name in folders if not name.startswith(".") and name not in SKIPPED_FOLDERS]
        found += [os.path.relpath(os.path.join(folder, name), root).replace(os.sep, "/") for name in names if is_test_file(name)]
    return sorted(found)


def part_of(path: str, parts: int) -> int:
    if path in SLOWEST_FIRST:
        return SLOWEST_FIRST.index(path) % parts + 1
    return int(hashlib.sha256(path.encode()).hexdigest(), 16) % parts + 1


def files_of_part(root: str, part: int, parts: int) -> list[str]:
    return [path for path in test_files(root) if part_of(path, parts) == part]


def main(arguments: list[str]) -> int:
    try:
        part, parts = map(int, arguments)
    except ValueError:
        part = parts = 0
    if not 1 <= part <= parts:
        print("usage: split_tests.py PART PARTS, with PART from 1 to PARTS", file=sys.stderr)
        return 2
    print("\n".join(files_of_part(ROOT, part, parts)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
