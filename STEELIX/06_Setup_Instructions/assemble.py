"""Restore the original sibling paths from a standalone STEELIX folder. No network access."""

from argparse import ArgumentParser
from pathlib import Path
from shutil import copy2, copytree

parser = ArgumentParser(description=__doc__)
parser.add_argument("destination", type=Path, help="New, empty workspace outside STEELIX")
target = parser.parse_args().destination.resolve()
team = Path(__file__).resolve().parents[1]
source = team / "01_Source_Code"
app = "hackfusion-grievance-platform"
if target == team or team in target.parents or target.exists():
    parser.error("Choose a new directory outside STEELIX. Existing paths are never overwritten.")
roots = {
    "Other_Files/" + app: app,
    "Backend": app + "/backend",
    "Database": app + "/supabase",
    "Frontend/Web": app + "/frontend",
    "Frontend/Mobile": "loksuno-mobile",
}
for name in roots:
    if not (source / name).is_dir():
        parser.error("Missing source folder " + name)
target.mkdir(parents=True)
for name, relative in roots.items():
    copytree(source / name, target / relative)
copy2(source / "Other_Files/render.yaml", target)
print("Ready at", target / app)
