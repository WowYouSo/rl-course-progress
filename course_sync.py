#!/usr/bin/env python3
"""Keep my course progress in git and carry it over to new versions of the course.

    python3 course_sync.py save ["message"]       commit everything and push
    python3 course_sync.py adopt <new project>    move my progress into a new course version

Two branches:
    upstream   the course exactly as the teacher shipped it, one commit per version
    main       upstream + my work

When the teacher releases an update:
    1. Open the new course in PyCharm so that the plugin creates the project, then close
       that project again without changing or checking anything in it.
    2. From this (old) project run:   python3 course_sync.py adopt "<path to the new project>"
    3. Reopen the new project and carry on there. The old folder is no longer needed.

`adopt` records the fresh course on `upstream` and merges it into `main`: files only the
teacher changed are updated, files only I changed are kept, files we both changed are
merged line by line (notebooks cell by cell). The teacher's hidden files, the virtualenv
and .idea are listed in .gitignore, so they always come from the freshly created project.

Needs only git and the Python standard library.
"""
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MAIN = "main"
UPSTREAM = "upstream"
HERE = Path(__file__).resolve().parent
MARKERS = ("<<<<<<< ", ">>>>>>> ")


def die(message):
    sys.exit(f"course_sync: {message}")


def say(message):
    print(f"==> {message}", flush=True)


def git(*args, cwd=None):
    """Run git, let it print what it wants, stop on failure."""
    if subprocess.run(["git", *args], cwd=cwd).returncode:
        die(f"`git {' '.join(args)}` failed, see above")


def git_out(*args, cwd=None):
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, stdout=subprocess.PIPE, text=True
    ).stdout.strip()


def git_ok(*args, cwd=None):
    return subprocess.run(["git", *args], cwd=cwd, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL).returncode == 0


# ---------------------------------------------------------------- save / adopt

def configure(cwd):
    """Apply the settings that git keeps per clone instead of in the history."""
    if not git_ok("show-ref", "--verify", f"refs/heads/{UPSTREAM}", cwd=cwd):
        git("branch", "-q", UPSTREAM, f"origin/{UPSTREAM}", cwd=cwd)
    # `upstream` has no .gitignore of its own, so the same rules also go to info/exclude.
    exclude = Path(cwd, git_out("rev-parse", "--git-path", "info/exclude", cwd=cwd))
    exclude.parent.mkdir(exist_ok=True)
    exclude.write_text(git_out("show", f"{MAIN}:.gitignore", cwd=cwd) + "\n")
    # Notebooks with outputs make pushes of tens of MB; with git's default buffer GitHub
    # answers such a push over https with "HTTP 408".
    git("config", "http.postBuffer", "157286400", cwd=cwd)
    git("config", "merge.notebook.name", "cell by cell notebook merge", cwd=cwd)
    git("config", "merge.notebook.driver",
        "python3 course_sync.py merge-notebook %O %A %B %P", cwd=cwd)
    git("config", "merge.task-info.name", "course structure with my progress", cwd=cwd)
    git("config", "merge.task-info.driver",
        "python3 course_sync.py merge-task-info %O %A %B %P", cwd=cwd)


def unresolved(cwd):
    """Conflicted files that still contain conflict markers."""
    names = git_out("diff", "--name-only", "--diff-filter=U", "-z", cwd=cwd).split("\0")
    found = []
    for name in filter(None, names):
        path = Path(cwd, name)
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace")
            if any(marker in text for marker in MARKERS):
                found.append(name)
    return found


def save(message=None, cwd=HERE):
    if git_out("branch", "--show-current", cwd=cwd) != MAIN:
        die(f"expected to be on the `{MAIN}` branch in {cwd}")
    configure(cwd)
    left = unresolved(cwd)
    if left:
        die("these files still contain <<<<<<< / >>>>>>> conflict blocks:\n  " + "\n  ".join(left))
    git("add", "-A", cwd=cwd)
    merging = Path(cwd, git_out("rev-parse", "--git-path", "MERGE_HEAD", cwd=cwd)).exists()
    if merging:
        git("commit", "-q", "--no-edit", cwd=cwd)
        say("Merge finished")
    elif git_ok("diff", "--cached", "--quiet", cwd=cwd):
        say("Nothing new to commit")
    else:
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        git("commit", "-q", "-m", message or f"Progress {stamp}", cwd=cwd)
        say("Committed")
    if git_ok("remote", "get-url", "origin", cwd=cwd):
        git("push", "-q", "origin", MAIN, UPSTREAM, cwd=cwd)
        say("Pushed")


def course_version(project):
    info = Path(project, "course-remote-info.yaml")
    found = re.search(r"^course_version:\s*(\S+)", info.read_text(), re.M) if info.is_file() else None
    return found.group(1) if found else "unknown"


def adopt(target):
    new = Path(target).expanduser().resolve()
    if not (new / "course-info.yaml").is_file():
        die(f"{new} is not a course project (no course-info.yaml)")
    if new == HERE:
        die("give the path to the NEW project; this one is the old one")
    if (new / ".git").exists():
        die(f"{new} already has a .git, so it has been adopted before")
    # The new project becomes the record of what the teacher shipped, so it has to be fresh.
    used = [p for pattern in ("*/*/task-info.yaml", "*/*/*/task-info.yaml") for p in new.glob(pattern)
            if re.search(r"^status: (?!Unchecked)", p.read_text(), re.M)]
    if used:
        die(f"{new} has already been worked in (e.g. {used[0].relative_to(new)}).\n"
            "Create the project again and adopt it before changing or checking anything.")

    save("Progress before the course update")

    say(f"Moving the history into {new}")
    shutil.copytree(HERE / ".git", new / ".git", symlinks=True)
    configure(new)

    # 1. The fresh course becomes the next commit on `upstream`; no file is touched.
    git("symbolic-ref", "HEAD", f"refs/heads/{UPSTREAM}", cwd=new)
    git("reset", "-q", cwd=new)
    git("add", "-A", cwd=new)
    label = f"course version {course_version(new)}"
    if git_ok("diff", "--cached", "--quiet", cwd=new):
        say("The teacher's files are the same as in the previous version")
    else:
        git("commit", "-q", "-m", f"{label.capitalize()}, as distributed", cwd=new)
        say("What the teacher changed:")
        git("--no-pager", "diff", "--stat", "HEAD~1", "HEAD", cwd=new)

    # 2. My work comes back, and the teacher's changes are merged into it.
    git("checkout", "-q", MAIN, cwd=new)
    say(f"Merging {label} into my work")
    merged = subprocess.run(
        ["git", "merge", "--no-edit", "-m", f"Merge {label}", UPSTREAM], cwd=new
    ).returncode == 0
    if not merged:
        print(f"""
The teacher and I changed the same places in the files marked CONFLICT above.
  .py files   resolve in PyCharm (Git | Resolve Conflicts) or edit the <<<<<<< / >>>>>>> blocks
  notebooks   open the notebook and fix the cells that contain <<<<<<< / >>>>>>> lines
Then, in {new}:
  python3 course_sync.py save""")
        sys.exit(1)
    save(cwd=new)
    say(f"Done. Open {new} in PyCharm; {HERE} is no longer needed.")


# ---------------------------------------------------------------- notebook merge driver

def source_of(cell):
    source = cell.get("source", "")
    return "".join(source) if isinstance(source, list) else source


def with_source(cell, text):
    cell = dict(cell)
    if isinstance(cell.get("source", []), list):
        cell["source"] = [line for line in re.split(r"(?<=\n)", text) if line]
    else:
        cell["source"] = text
    return cell


def merge_text(base, mine, theirs):
    """Three-way merge of text. Returns (text, has_conflicts)."""
    with tempfile.TemporaryDirectory() as tmp:
        paths = []
        for name, text in (("mine", mine), ("base", base), ("theirs", theirs)):
            path = Path(tmp, name)
            path.write_bytes(text.encode("utf-8"))
            paths.append(str(path))
        result = subprocess.run(
            ["git", "merge-file", "-p", "-L", "mine", "-L", "base", "-L", "course update", *paths],
            stdout=subprocess.PIPE,
        )
    if not 0 <= result.returncode < 128:
        raise RuntimeError("git merge-file failed")
    return result.stdout.decode("utf-8"), result.returncode > 0


def merge_cell(base, mine, theirs):
    """Three-way merge of one cell. Returns (cell, has_conflicts)."""
    if mine == base:
        return theirs, False
    if theirs == base or theirs == mine:
        return mine, False
    b, m, t = source_of(base), source_of(mine), source_of(theirs)
    if m == b:
        text, conflict = t, False
    elif t in (b, m):
        text, conflict = m, False
    else:
        text, conflict = merge_text(b, m, t)
    # Outputs and metadata describe my own run, so mine win, unless the teacher turned
    # the cell into a different kind of cell.
    frame = theirs if theirs.get("cell_type") != base.get("cell_type") else mine
    return with_source(frame, text), conflict


def merge_notebooks(base, mine, theirs):
    """Three-way merge of notebooks, matching cells by id. Returns (notebook, problems)."""
    tables = []
    for notebook in (base, mine, theirs):
        cells = notebook.get("cells", [])
        ids = [cell.get("id") for cell in cells]
        if None in ids or len(set(ids)) != len(ids):
            return None, ["cells have no unique ids, so they cannot be matched"]
        tables.append(dict(zip(ids, cells)))
    base_cells, mine_cells, theirs_cells = tables

    conflicted, cells = [], []
    # The new course version decides which cells exist and in which order ...
    for cell_id, theirs_cell in theirs_cells.items():
        if cell_id in mine_cells:
            blank = {"cell_type": theirs_cell.get("cell_type"), "source": []}
            cell, conflict = merge_cell(base_cells.get(cell_id, blank), mine_cells[cell_id], theirs_cell)
            cells.append(cell)
            if conflict:
                conflicted.append((cell_id, "the teacher and I changed the same lines"))
        elif cell_id not in base_cells or theirs_cell != base_cells[cell_id]:
            cells.append(theirs_cell)  # new, or changed by the teacher after I deleted it
    # ... and the cells only I have go back after the cell they used to follow.
    previous = None
    for cell_id, cell in mine_cells.items():
        if cell_id not in theirs_cells:
            if cell_id in base_cells:
                if source_of(cell) == source_of(base_cells[cell_id]):
                    continue  # removed by the teacher, never edited by me
                conflicted.append((cell_id, "the teacher removed a cell I had edited; mine is kept"))
            position = next((i + 1 for i, c in enumerate(cells) if c.get("id") == previous), 0)
            cells.insert(position, cell)
        previous = cell_id

    merged = dict(mine)
    merged["cells"] = cells
    if mine.get("metadata") == base.get("metadata"):
        merged["metadata"] = theirs.get("metadata", {})
    merged["nbformat"], merged["nbformat_minor"] = max(
        (nb.get("nbformat", 4), nb.get("nbformat_minor", 0)) for nb in (mine, theirs)
    )
    order = {cell.get("id"): number for number, cell in enumerate(cells, start=1)}
    return merged, [f"cell {order[cell_id]}: {why}" for cell_id, why in conflicted]


def merge_notebook(base_path, mine_path, theirs_path, name):
    """Entry point for git: write the result over `mine_path`, return 1 on conflicts."""
    try:
        base, mine, theirs = (
            json.loads(Path(p).read_text(encoding="utf-8")) for p in (base_path, mine_path, theirs_path)
        )
        merged, problems = merge_notebooks(base, mine, theirs)
    except (ValueError, RuntimeError) as error:
        merged, problems = None, [f"cannot be merged automatically ({error})"]
    if merged is None:
        problems.append(f"my version is kept; the teacher's is `git show {UPSTREAM}:\"{name}\"`")
    else:
        text = json.dumps(merged, indent=1, ensure_ascii=False) + "\n"
        Path(mine_path).write_text(text, encoding="utf-8")
    for problem in problems:
        print(f"{name}: {problem}", file=sys.stderr)
    return 1 if problems else 0


# ---------------------------------------------------------------- task-info.yaml merge driver

PROGRESS_KEYS = ("status", "feedback", "record")  # the result of my last check
TOP_LEVEL_KEY = r"[A-Za-z_][\w-]*:"
FILE_ENTRY = r"\s*- name:"


def chunks(text, start):
    """Split text at the lines that match `start`. Returns [[first line or None, chunk]]."""
    found = [[None, ""]]
    for line in text.splitlines(keepends=True):
        if re.match(start, line):
            found.append([line, ""])
        found[-1][1] += line if line.endswith("\n") else line + "\n"
    return found


def key_of(first_line):
    return first_line.split(":")[0] if first_line else None


def file_name(first_line):
    return first_line.split("name:", 1)[1].strip().strip("\"'")


def merge_task_info_text(mine_text, theirs_text, is_mine):
    """The teacher's description of a task with my progress put back into it.

    Mine are the result of the last check and the entries of the files I created myself
    (`is_mine(name)` tells whether such a file is really kept in my branch). Everything
    else in task-info.yaml belongs to the course, so the teacher's version is taken.
    """
    mine = {key_of(first): text for first, text in chunks(mine_text, TOP_LEVEL_KEY)}
    progress = [mine[key] for key in PROGRESS_KEYS if key in mine]
    merged = []
    for first, text in chunks(theirs_text, TOP_LEVEL_KEY):
        key = key_of(first)
        if key in PROGRESS_KEYS:
            merged += progress
            progress = []
            continue
        if key == "files" and "files" in mine:
            shipped = {file_name(entry) for entry, _ in chunks(text, FILE_ENTRY) if entry}
            created = [
                entry_text for entry, entry_text in chunks(mine["files"], FILE_ENTRY)
                if entry and "learner_created: true" in entry_text
                and file_name(entry) not in shipped and is_mine(file_name(entry))
            ]
            if created:
                text = (text if shipped else "files:\n") + "".join(created)
        merged.append(text)
    return "".join(merged + progress)


def merge_task_info(base_path, mine_path, theirs_path, name):
    """Entry point for git: write the result over `mine_path`."""
    mine_text, theirs_text = (Path(p).read_text(encoding="utf-8") for p in (mine_path, theirs_path))
    if not all(re.search(r"^status:", text, re.M) for text in (mine_text, theirs_text)):
        # Not the layout this was written for: leave it to the ordinary text merge.
        return min(1, abs(subprocess.run(["git", "merge-file", "-L", "mine", "-L", "base", "-L",
                                          "course update", mine_path, base_path, theirs_path]).returncode))
    folder = Path(name).parent.as_posix()
    merged = merge_task_info_text(
        mine_text, theirs_text, lambda entry: git_ok("cat-file", "-e", f"HEAD:{folder}/{entry}")
    )
    Path(mine_path).write_text(merged, encoding="utf-8")
    return 0


def main(argv):
    command, args = (argv[0], argv[1:]) if argv else (None, [])
    if command == "save" and len(args) <= 1:
        save(*args)
    elif command == "adopt" and len(args) == 1:
        adopt(args[0])
    elif command == "merge-notebook" and len(args) == 4:
        sys.exit(merge_notebook(*args))
    elif command == "merge-task-info" and len(args) == 4:
        sys.exit(merge_task_info(*args))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
