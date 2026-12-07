import os
import re
import json
import shutil
from datetime import datetime

# ==========================================
# CONFIGURATION - UPDATE THESE PATHS
# ==========================================
SOURCE_DIR = r"C:\Users\dsnst\OneDrive\Desktop\Subjects\UDFS4U\Old_Drive_Files"
REPO_UDFS_DIR = r"C:\Users\dsnst\OneDrive\Desktop\Subjects\UDFS4U\repo\udfs4u\udfs"
DEFAULT_OWNER = "did14167"
TODAY = datetime.now().strftime("%Y-%m-%d")

# Add any UDF names that belong in udfs/library instead of udfs/main
LIBRARY_UDFS = {"logi5"}

# ==========================================
# MIGRATION LOGIC
# ==========================================
def parse_filename(filename):
    """
    Matches common Casio ClassPad naming conventions:
      - aroc.txt -> ('aroc', 'aroc.txt')
      - aroc-(Text).xcp / aroc(program-text).xcp -> ('aroc', 'aroc-(Text).xcp')
      - aroc-(Program).xcp / aroc(program).xcp -> ('aroc', 'aroc-(Program).xcp')
    """
    lower = filename.lower()
    if lower.endswith(".txt"):
        base = filename[:-4].strip()
        return base.lower(), f"{base.lower()}.txt"

    if lower.endswith(".xcp"):
        # Strip trailing suffixes like -(Text), (program-text), -(Program), (program)
        match = re.match(r"^([a-zA-Z0-9_]+?)[\s\-_]*\((?:program[\s\-_]*)?(text|program)\)\.xcp$", filename, re.IGNORECASE)
        if match:
            base = match.group(1).lower()
            kind = match.group(2).lower()
            clean_name = f"{base}-(Text).xcp" if "text" in kind else f"{base}-(Program).xcp"
            return base, clean_name

        # Fallback if .xcp has no suffix (assumes runnable Program)
        base = filename[:-4].strip().lower()
        return base, f"{base}-(Program).xcp"

    return None, None


def migrate():
    if not os.path.exists(SOURCE_DIR):
        print(f"ERROR: Source folder not found: {SOURCE_DIR}")
        return

    grouped_files = {}

    # 1. Scan all files recursively inside SOURCE_DIR
    for root, _, files in os.walk(SOURCE_DIR):
        for file in files:
            udf_name, target_filename = parse_filename(file)
            if not udf_name:
                continue

            full_path = os.path.join(root, file)
            grouped_files.setdefault(udf_name, []).append((full_path, target_filename))

    if not grouped_files:
        print("No .txt or .xcp files found to migrate.")
        return

    # 2. Create per-UDF folders, copy files, and generate meta.json
    for udf_name, file_list in sorted(grouped_files.items()):
        category = "library" if udf_name in LIBRARY_UDFS else "main"
        target_dir = os.path.join(REPO_UDFS_DIR, category, udf_name)
        os.makedirs(target_dir, exist_ok=True)

        copied_names = []
        for src_path, target_filename in file_list:
            dest_path = os.path.join(target_dir, target_filename)
            shutil.copy2(src_path, dest_path)
            copied_names.append(target_filename)

        # Generate meta.json if it doesn't already exist
        meta_path = os.path.join(target_dir, "meta.json")
        if not os.path.exists(meta_path):
            has_program = any("-(Program).xcp" in f for f in copied_names)
            meta_data = {
                "name": udf_name,
                "category": category,
                "wace_topic": "Unassigned",
                "owner": DEFAULT_OWNER,
                "status": "finished" if has_program else "in-progress",
                "qa_verified": False,
                "approved": True,
                "lifecycle": "active",
                "last_updated": TODAY
            }
            with open(meta_path, "w", encoding="utf-8") as f:
                json.dump(meta_data, f, indent=2)

        print(f"[OK] {category}/{udf_name} -> {', '.join(copied_names)} + meta.json")

    print(f"\nDone! Migrated {len(grouped_files)} UDFs into {REPO_UDFS_DIR}")


if __name__ == "__main__":
    migrate()
