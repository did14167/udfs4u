import os
import re
import json

REPO_UDFS_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "udfs"))


def get_scope(clean_rel_path):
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


def get_callable_name(udf_folder_name):
    # Matches calls like logi5(...) in .txt even when folder is named logi5-(function)
    return re.sub(r"-\(function\)$", "", udf_folder_name, flags=re.IGNORECASE).strip().lower()


def update_dependencies():
    if not os.path.exists(REPO_UDFS_DIR):
        print(f"ERROR: udfs folder not found at {REPO_UDFS_DIR}")
        return

    all_udfs = []
    lib_by_scope = {}

    # 1. Discover all UDF folders (anything containing meta.json)
    for category in ("library", "main"):
        cat_dir = os.path.join(REPO_UDFS_DIR, category)
        if not os.path.exists(cat_dir):
            continue

        for root, _, files in os.walk(cat_dir):
            if "meta.json" not in files:
                continue

            rel_path = os.path.relpath(root, cat_dir)
            parent_rel = os.path.dirname(rel_path)
            udf_folder_name = os.path.basename(root)
            scope = get_scope("" if parent_rel == "." else parent_rel)
            call_name = get_callable_name(udf_folder_name)

            txt_files = [os.path.join(root, f) for f in files if f.lower().endswith(".txt")]
            code = ""
            for tf in txt_files:
                try:
                    with open(tf, "r", encoding="utf-8", errors="ignore") as f:
                        code += f.read() + "\n"
                except Exception:
                    pass

            entry = {
                "category": category,
                "rel_path": rel_path,
                "meta_path": os.path.join(root, "meta.json"),
                "udf_name": udf_folder_name,
                "call_name": call_name,
                "scope": scope,
                "has_txt": bool(txt_files),
                "code": code,
            }
            all_udfs.append(entry)

            if category == "library":
                lib_by_scope.setdefault(scope, []).append((udf_folder_name, call_name))

    # 2. Scan .txt files strictly against actual library UDFs in the same scope
    updated_count = 0
    for entry in sorted(all_udfs, key=lambda e: (e["category"], e["rel_path"])):
        candidates = lib_by_scope.get(entry["scope"], [])

        if entry["has_txt"]:
            found_deps = set()
            for lib_folder_name, call_name in candidates:
                if lib_folder_name.lower() == entry["udf_name"].lower():
                    continue
                pattern = rf"(?<![a-zA-Z0-9_]){re.escape(call_name)}\s*\(|\\{re.escape(call_name)}(?![a-zA-Z0-9_])"
                if re.search(pattern, entry["code"], re.IGNORECASE):
                    found_deps.add(lib_folder_name)
            new_deps = sorted(found_deps)
        else:
            new_deps = None

        with open(entry["meta_path"], "r", encoding="utf-8-sig") as f:
            meta = json.load(f)

        old_deps = meta.get("dependencies", [])
        old_cat = meta.get("category")

        valid_lib_names = {lf for lf, _ in candidates}
        final_deps = new_deps if new_deps is not None else [d for d in old_deps if d in valid_lib_names]

        if final_deps != old_deps or old_cat != entry["category"]:
            meta["category"] = entry["category"]
            meta["dependencies"] = final_deps
            with open(entry["meta_path"], "w", encoding="utf-8") as f:
                json.dump(meta, f, indent=2)
            updated_count += 1
            print(f"[UPDATED] {entry['category']}/{entry['rel_path']} -> deps: {final_deps}")

    print(f"\nDone! Refreshed {updated_count} meta.json file(s) out of {len(all_udfs)} UDFs.")


if __name__ == "__main__":
    update_dependencies()