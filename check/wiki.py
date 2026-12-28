"""Makes the wiki from docs/: python3 check/wiki.py <folder of the wiki> <where links to other files of the project lead>"""
import re
import shutil
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
docs = root / "docs"


def anchors(text):
    """The names that headings get in a link, as GitHub and Forgejo make them."""
    return {re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-") for h in re.findall(r"^#+ (.+)$", text, re.M)}


def convert(page, names, files):
    def link(m):
        path, _, anchor = m[1].partition("#")
        target = (page.parent / path).resolve() if path else page
        if not target.is_file() or anchor and anchor not in anchors(target.read_text()):
            sys.exit(f"{page.name}: broken link {m[1]}")
        if target.parent != docs:
            where = f"{files}/{target.relative_to(root)}"
        else:
            where = names.get(target, target.name) if path else ""  # a picture keeps its name
        return f"]({where}{'#' + anchor if anchor else ''})"

    text = re.sub(r"\]\((?!https?:)([^)\s]+)\)", link, page.read_text())
    return text.split("\n", 2)[2]  # the wiki shows the title itself


def main(out, files):
    pages = sorted(docs.glob("*.md"))
    names = {p: "Home" if p.name == "README.md" else p.read_text().split("\n")[0].removeprefix("# ").replace(" ", "-") for p in pages}
    made = {f"{names[p]}.md": convert(p, names, files) for p in pages}
    # The sidebar: the links of the start page, below its headings.
    parts = re.findall(r"^## (.+)\n+((?:(?:- |\d+\. )\[.+\n)+)", made["Home.md"], re.M)
    lines = [f"**{title}**\n\n" + "".join(f"- {found}\n" for found in re.findall(r"^(?:- |\d+\. )(\[.+?\]\(.+?\))", links, re.M)) for title, links in parts]
    made["_Sidebar.md"] = "[**Home**](Home)\n\n" + "\n".join(lines)
    out.mkdir(exist_ok=True)
    for old in [*out.glob("*.md"), *out.glob("*.png")]:
        old.unlink()
    for name, text in made.items():
        (out / name).write_text(text)
    for picture in docs.glob("*.png"):
        shutil.copy(picture, out)


main(Path(sys.argv[1]), sys.argv[2].rstrip("/"))
