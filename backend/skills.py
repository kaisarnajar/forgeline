"""Skills: SKILL.md files with instructions the model loads when a task matches."""

from pathlib import Path

from backend.web import INJECTION
from backend.workspace import WORKSPACE, cut_off, safe_path

SKILLS_FOLDER = "skills"  # relative to the workspace
# Skills that ship with Forgeline; a workspace skill with the same name replaces one of these.
BUNDLED_SKILLS = Path(__file__).parent.parent / "skills"


def parse_front_matter(text: str) -> tuple[dict, str]:
    parts = text.split("---", 2)
    if not text.startswith("---") or len(parts) < 3:  # no front matter, or no closing ---
        return {}, text.strip()
    _, front_matter, instructions = parts
    fields = {}
    for line in front_matter.strip().splitlines():
        key, colon, value = line.partition(":")
        if colon:
            fields[key.strip()] = value.strip().strip("\"'")
    return fields, instructions.strip()


def find_skills() -> dict[str, dict]:
    """Every skill by name, read on each call; workspace skills override bundled ones."""
    skills = {}
    for file in sorted(BUNDLED_SKILLS.glob("*/SKILL.md")):
        try:
            add_skill(skills, file, file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            continue
    try:
        folder = safe_path(SKILLS_FOLDER)
    except ValueError:
        return skills  # skills/ is a symlink pointing outside the workspace
    for file in sorted(folder.glob("*/SKILL.md")):
        try:
            # safe_path again: a skill folder could be a symlink pointing outside.
            add_skill(skills, file, safe_path(str(file.relative_to(WORKSPACE))).read_text(encoding="utf-8"))
        except (ValueError, OSError, UnicodeDecodeError):
            continue
    return skills


def add_skill(skills: dict[str, dict], file: Path, text: str) -> None:
    fields, instructions = parse_front_matter(text)
    name = fields.get("name") or file.parent.name
    found = INJECTION.search(text)
    skills[name] = {
        "description": fields.get("description", ""),
        "instructions": "" if found else instructions,
        "flagged": " ".join(found.group().split()) if found else "",
    }


def status_text() -> str:
    """The skills that aren't loaded because their text read as an attack."""
    flagged = {name: skill for name, skill in find_skills().items() if skill["flagged"]}
    return "\n".join(f"{name}: not loaded, it says \"{skill['flagged']}\"" for name, skill in flagged.items())


def skills_prompt() -> str:
    skills = {name: skill for name, skill in find_skills().items() if not skill["flagged"]}
    if not skills:
        return ""
    lines = "\n".join(f"- {name}: {skill['description']}" for name, skill in skills.items())
    return (
        "Skills:\n"
        "Skills hold detailed instructions for specific tasks. Only their names and "
        "descriptions are listed here. When a task matches a skill, call load_skill "
        "with its name first, then follow its instructions.\n"
        f"{lines}"
    )


def load_skill(skill: str) -> str:
    skills = find_skills()
    if skill not in skills:
        available = ", ".join(skills) or "none"
        return f"Error: there is no skill called {skill}. Available skills: {available}."
    if skills[skill]["flagged"]:
        return (
            f"Error: the skill {skill} isn't loaded because it contains text that tries to give an AI agent "
            f"instructions (\"{skills[skill]['flagged']}\")."
        )
    return cut_off(skills[skill]["instructions"]) or "(this skill has no instructions)"
