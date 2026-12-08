import os
import re
import sys
import json
import shutil
from datetime import datetime

# ==========================================
# CONFIGURATION
# ==========================================
# Verify this matches your source folder (or pass a path as an argument when running)
SOURCE_DIR = r"C:\Users\dsnst\OneDrive\Desktop\Subjects\UDFS4U\CASIO"
REPO_UDFS_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "udfs"))
DEFAULT_OWNER = "did14167"
TODAY = datetime.now().strftime("%Y-%m-%d")

# Explicit library folder names (in addition to auto-detected subprograms from .txt files)
LIBRARY_KEYWORDS = {"library", "lib", "subprograms"}

# Wrapper/export folders to strip so .txt, -(Text).xcp, and -(Program).xcp merge together
TEXT_BUCKET_FOLDERS = {"xcp(program-text)", "xcp(text)", "program-text"}
PROGRAM_BUCKET_FOLDERS = {"xcp(program)", "program"}
BUCKET_FOLDERS = TEXT_BUCKET_FOLDERS | PROGRAM_BUCKET_FOLDERS | {"txt", "txt_out", "mfix"}


# ==========================================
# MIGRATION + AUTO SUBPROGRAM DETECTION
# ==========================================
def clean_folder_name(folder_name):
    return folder_name.lstrip("., ").strip().lower()


def is_bucket_folder(folder_name):
    return clean_folder_name(folder_name) in BUCKET_FOLDERS


def is_explicit_library_path(rel_path):
    parts = {p.lower() for p in rel_path.split(os.sep) if p}
    return bool(parts & LIBRARY_KEYWORDS)


def parse_filename(filename, folder_path=""):
    lower = filename.lower()
    if lower.endswith(".txt"):
        base = filename[:-4].strip()
        return base.lower(), f"{base.lower()}.txt"

    if lower.endswith(".xcp"):
        stem = filename[:-4]
        base = re.sub(
            r"[\s\-_]*\((?:program[\s\-_]*)?(?:text|program)\)$",
            "",
            stem,
            flags=re.IGNORECASE,
        ).strip().lower()

        folder_parts = {clean_folder_name(p) for p in folder_path.split(os.sep) if p}
        in_text_folder = bool(folder_parts & TEXT_BUCKET_FOLDERS)
        has_text_suffix = bool(re.search(r"\((?:program[\s\-_]*)?text\)\.xcp$", lower))

        if has_text_suffix or in_text_folder:
            return base, f"{base}-(Text).xcp"
        return base, f"{base}-(Program).xcp"

    return None, None


def get_scope(clean_rel_path):
    """
    Scopes dependency scanning to Subject + Version (and Draft if present):
      - METHODS/v0/Draft 0/... -> 'methods/v0/draft 0'
      - METHODS/v0/Draft 1/... -> 'methods/v0/draft 1'
      - SPESH/v0/Complex/...   -> 'spesh/v0'
    """
    if not clean_rel_path:
        return "root"
    parts = [p.lower() for p in clean_rel_path.split(os.sep) if p]

    scope_parts = []
    for idx, part in enumerate(parts):
        scope_parts.append(part)
        if re.match(r"^v\d+$", part):
            if idx + 1 < len(parts) and parts[idx + 1].startswith("draft"):
                scope_parts.append(parts[idx + 1])
            break
    return "/".join(scope_parts)


def migrate(source_dir):
    if not os.path.exists(source_dir):
        print(f"ERROR: Source folder not found: {source_dir}")
        return

    print(f"Source:      {source_dir}")
    print(f"Destination: {REPO_UDFS_DIR}\n")

    # Key: (clean_rel_path, udf_name) -> list of (src_path, target_filename)
    grouped = {}
    scoped_udf_names = {}
    scoped_txt_contents = {}

    # 1. Scan all files while preserving the folder hierarchy
    for root, _, files in os.walk(source_dir):
        rel_path = os.path.relpath(root, source_dir)
        if rel_path == ".":
            rel_path = ""

        path_parts = [p for p in rel_path.split(os.sep) if p and not is_bucket_folder(p)]
        clean_rel_path = os.sep.join(path_parts)
        scope = get_scope(clean_rel_path)

        for file in files:
            udf_name, target_filename = parse_filename(file, root)
            if not udf_name:
                continue

            full_path = os.path.join(root, file)
            key = (clean_rel_path, udf_name)

            grouped.setdefault(key, []).append((full_path, target_filename))
            scoped_udf_names.setdefault(scope, set()).add(udf_name)

            if target_filename.endswith(".txt"):
                try:
                    with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
                        scoped_txt_contents.setdefault(scope, {})[key] = f.read()
                except Exception:
                    pass

    if not grouped:
        print("No .txt or .xcp files found to migrate.")
        return

    # 2. Scan .txt files per scope to map dependencies and detect subprograms
    dependencies_map = {}
    detected_subprograms = {}

    for scope, txt_dict in scoped_txt_contents.items():
        candidates = sorted(scoped_udf_names.get(scope, set()))
        for (clean_rel_path, udf_name), code in txt_dict.items():
            found_deps = []
            for candidate in candidates:
                if candidate == udf_name:
                    continue
                pattern = rf"(?<![a-zA-Z0-9_]){re.escape(candidate)}\s*\(|\\{re.escape(candidate)}(?![a-zA-Z0-9_])"
                if re.search(pattern, code, re.IGNORECASE):
                    found_deps.append(candidate)
                    detected_subprograms.setdefault(scope, set()).add(candidate)
            dependencies_map[(scope, clean_rel_path, udf_name)] = found_deps

    # 3. Create folders in main/ or library/, copy files, and write meta.json
    counts = {"main": 0, "library": 0}

    for (clean_rel_path, udf_name), file_list in sorted(grouped.items()):
        scope = get_scope(clean_rel_path)
        is_subprogram = udf_name in detected_subprograms.get(scope, set())
        category = "library" if (is_subprogram or is_explicit_library_path(clean_rel_path)) else "main"
        counts[category] += 1

        target_dir = os.path.join(REPO_UDFS_DIR, category, clean_rel_path, udf_name)
        os.makedirs(target_dir, exist_ok=True)

        copied_names = []
        seen_targets = set()
        for src_path, target_filename in file_list:
            if target_filename in seen_targets:
                print(f"[WARN] Duplicate target {target_filename} in {clean_rel_path}/{udf_name} (overwriting with {src_path})")
            seen_targets.add(target_filename)

            dest_path = os.path.join(target_dir, target_filename)
            shutil.copy2(src_path, dest_path)
            if target_filename not in copied_names:
                copied_names.append(target_filename)

        deps = dependencies_map.get((scope, clean_rel_path, udf_name), [])
        topic = clean_rel_path.replace(os.sep, "/") if clean_rel_path else "Unassigned"

        meta_path = os.path.join(target_dir, "meta.json")
        has_program = any("-(Program).xcp" in f for f in copied_names)
        meta_data = {
            "name": udf_name,
            "category": category,
            "wace_topic": topic,
            "owner": DEFAULT_OWNER,
            "dependencies": deps,
            "status": "finished" if has_program else "in-progress",
            "qa_verified": False,
            "approved": True,
            "lifecycle": "active",
            "last_updated": TODAY,
        }
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(meta_data, f, indent=2)

        dep_str = f" | deps [{scope}]: {deps}" if deps else ""
        print(f"[OK] {category}/{topic}/{udf_name} -> {', '.join(copied_names)}{dep_str}")

    print("\n--- Auto-detected subprograms (placed in library/) ---")
    for scope, subs in sorted(detected_subprograms.items()):
        print(f"  [{scope}]: {sorted(subs)}")

    print(f"\nDone! Migrated {len(grouped)} UDF folders ({counts['main']} main, {counts['library']} library).")


if __name__ == "__main__":
    chosen_source = sys.argv[1] if len(sys.argv) > 1 else SOURCE_DIR
    migrate(chosen_source)