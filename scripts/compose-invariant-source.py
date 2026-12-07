#!/usr/bin/env python3
"""Materialize a release's exact source as a tracked invariant workspace."""

import argparse
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile
import tempfile
import tomllib

ROOT = Path(__file__).resolve().parents[1]
PROVENANCE = "invariant-source.json"
SHA = re.compile(r"[0-9a-f]{40}")
PACKAGE_SOURCES = {
    "rafter": {"rafter": "."},
    "rafter-runtime": {
        f"rafter-{name}": f"crates/rafter-{name}"
        for name in ("runtime", "runtime-api", "storage", "crc32")
    },
    "rafter-app": {
        name: f"crates/{name}" for name in ("rafter-app", "rafter-service")
    },
    "rafter-transport": {
        name: f"crates/{name}" for name in ("rafter-codec", "rafter-transport-tls")
    },
    "rafter-starter": {"rafter-starter": "."},
    "rafter-multiraft": {"rafter-multiraft": "."},
}
RELEASE_REPOS = PACKAGE_SOURCES.keys() - {"rafter-multiraft"}
OWNERS = {
    package: repo
    for repo, packages in PACKAGE_SOURCES.items()
    for package in packages
}
QUALIFICATION_TEST_PACKAGES = {"rafter-invariant-test", "rafter-invariant-test-macros"}
GIT_DEPENDENCY = re.compile(
    r'^([\w-]+)(\s*=\s*\{\s*)git\s*=\s*"https://github\.com/zraftz/([\w-]+)\.git"'
    r'\s*,\s*rev\s*=\s*"([0-9a-f]{40})"(.*\}\s*)$',
    re.MULTILINE,
)
WORKSPACE_DEPENDENCIES = re.compile(
    r"^\[workspace\.dependencies\]\n.*?(?=^\[|\Z)", re.MULTILINE | re.DOTALL,
)
REGISTRY = "registry+https://github.com/rust-lang/crates.io-index"
GIT_ENV = {
    **{key: value for key, value in os.environ.items() if not key.startswith("GIT_")},
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_ATTR_NOSYSTEM": "1",
    "GIT_NO_REPLACE_OBJECTS": "1",
}


def git(directory, *args):
    return subprocess.check_output(["git", "-C", str(directory), *args], env=GIT_ENV)


def json_file(path):
    return json.loads(path.read_bytes())


def revision(value):
    if not isinstance(value, str) or not SHA.fullmatch(value):
        raise ValueError(f"expected exact lowercase Git commit, got {value!r}")
    return value


def release_manifest(raw):
    manifest = json.loads(raw)
    if manifest.keys() != {"schema", "wire_format", "storage_format", "revisions"}:
        raise ValueError("release manifest must declare schema and v1 formats and all component revisions")
    if any(type(manifest[key]) is not int or manifest[key] != 1 for key in (
        "schema", "wire_format", "storage_format",
    )):
        raise ValueError("the source snapshot supports release manifest format v1")
    if manifest["revisions"].keys() != RELEASE_REPOS:
        raise ValueError("release manifest must pin exactly the shipped Rafter repositories")
    for commit in manifest["revisions"].values():
        revision(commit)
    return manifest


def source_location(source_root, scratch, repo, commit):
    if source_root is not None:
        path = source_root / repo
    else:
        path = scratch / repo
        path.mkdir()
        git(path, "init", "--bare", "--quiet", "--object-format=sha1")
        git(path, "fetch", "--quiet", "--no-tags", "--depth=1",
            f"https://github.com/zraftz/{repo}.git", commit)
    if git(path, "rev-parse", "--verify", f"{commit}^{{commit}}").decode().strip() != commit:
        raise ValueError(f"{repo} does not contain the exact commit {commit}")
    return path


def tree_at(repo, obj):
    selector = obj if ":" in obj else f"{obj}^{{tree}}"
    if git(repo, "cat-file", "-t", selector).decode().strip() != "tree":
        raise ValueError(f"not a source tree: {obj}")
    return git(repo, "rev-parse", "--verify", selector).decode().strip()


def safe_path(name):
    path = PurePosixPath(name)
    if (path.is_absolute() or not path.parts or str(path) != name
            or any(part == ".." or part.lower() in {".git", ".gitattributes"} for part in path.parts)):
        raise ValueError(f"unsafe source path: {name}")
    return path


def tracked_blobs(repo, tree):
    entries = {}
    raw = git(repo, "ls-tree", "-r", "-z", tree)
    for entry in raw.split(b"\0")[:-1]:
        attributes, name = entry.decode().split("\t", 1)
        mode, kind, digest = attributes.split()
        path = safe_path(name)
        if kind != "blob" or mode not in ("100644", "100755"):
            raise ValueError(f"unsupported tracked file mode {mode} for {path}")
        entries[str(path)] = (mode, digest)
    return entries


def blob_id(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()


def copy_tree(repo, tree, destination):
    entries = tracked_blobs(repo, tree)
    with tarfile.open(fileobj=io.BytesIO(git(repo, "archive", "--format=tar", tree)), mode="r:") as archive:
        for member in archive:
            name = member.name.rstrip("/")
            path = safe_path(name)
            if member.isdir():
                continue
            if not member.isfile() or name not in entries:
                raise ValueError(f"unexpected source archive entry: {name}")
            mode, expected = entries.pop(name)
            data = archive.extractfile(member).read()
            if blob_id(data) != expected:
                raise ValueError(f"source archive does not preserve the Git blob for {name}")
            target = destination / path
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as output:
                output.write(data)
            target.chmod(0o755 if mode == "100755" else 0o644)
    if entries:
        raise ValueError(f"tracked source was omitted from the archive: {sorted(entries)[0]}")


def qualification_package_matches(name, pinned, qualification):
    if qualification is None:
        raise ValueError(f"missing qualification source identity for {name}")
    package = f"crates/{name}"
    pinned_tree = tree_at(ROOT, f"{pinned}:{package}")
    qualification_tree = tree_at(ROOT, f"{qualification}:{package}")
    if pinned_tree != qualification_tree:
        raise ValueError(f"{name} at {pinned} differs from the selected qualification package")


def localize_dependencies(path, prefix, qualification=None):
    original = path.read_text()

    def replace(match):
        name, separator, repo, pinned, suffix = match.groups()
        if repo == "rafter-qualification" and name in QUALIFICATION_TEST_PACKAGES:
            qualification_package_matches(name, pinned, qualification)
        elif OWNERS.get(name) != repo:
            raise ValueError(f"unexpected Git dependency {name} from {repo} in {path}")
        return f'{name}{separator}path = "{prefix}{name}"{suffix}'

    localized = GIT_DEPENDENCY.sub(replace, original)
    if re.search(r"\bgit\s*=", localized):
        raise ValueError(f"unmapped Git dependency in {path}")
    path.write_text(localized)


def inherited_qualification_aliases(package_manifest, upstream_manifest, qualification):
    aliases = set()
    upstream = upstream_manifest.get("workspace", {}).get("dependencies", {})
    tables = [package_manifest, *package_manifest.get("target", {}).values()]
    for table in tables:
        for section in ("dependencies", "dev-dependencies", "build-dependencies"):
            for name, dependency in table.get(section, {}).items():
                if (name not in QUALIFICATION_TEST_PACKAGES
                        or not isinstance(dependency, dict) or dependency.get("workspace") is not True):
                    continue
                definition = upstream.get(name)
                if (not isinstance(definition, dict) or definition.keys() != {"git", "rev"}
                        or definition["git"] != "https://github.com/zraftz/rafter-qualification.git"):
                    raise ValueError(f"unsupported upstream workspace definition for {name}")
                qualification_package_matches(name, revision(definition["rev"]), qualification)
                aliases.add(name)
    return aliases


def workspace_manifest(destination, qualification, qualification_aliases):
    path = destination / "Cargo.toml"
    original = path.read_text()
    packages = sorted({*tomllib.loads(original)["workspace"]["members"],
                       *(f"crates/{name}" for name in OWNERS)})
    members = "members = [\n" + "".join(f'    "{name}",\n' for name in packages) + "]"
    rewritten, count = re.subn(r"^members = \[.*?\]", members, original, count=1,
                               flags=re.MULTILINE | re.DOTALL)
    if count != 1:
        raise ValueError("qualification workspace has no unambiguous member list")
    declared = tomllib.loads(original)["workspace"]["dependencies"]
    for name in qualification_aliases & declared.keys():
        definition = declared[name]
        if definition != {"path": f"crates/{name}"} and (
            not isinstance(definition, dict)
            or definition.keys() != {"git", "rev"}
            or definition["git"] != "https://github.com/zraftz/rafter-qualification.git"
        ):
            raise ValueError(f"qualification workspace overrides the reviewed helper location for {name}")
    additional = "".join(
        f'{name} = {{ path = "crates/{name}" }}\n'
        for name in sorted((OWNERS.keys() | qualification_aliases) - declared.keys())
    )
    rewritten, count = WORKSPACE_DEPENDENCIES.subn(
        lambda match: match[0].rstrip() + "\n" + additional + "\n", rewritten, count=1,
    )
    if count != 1:
        raise ValueError("qualification workspace has no unambiguous dependency list")
    path.write_text(rewritten)
    localize_dependencies(path, "crates/", qualification)
    for package in packages:
        localize_dependencies(destination / package / "Cargo.toml", "../", qualification)


def registry_pins(lockfile):
    pins = set()
    lock = tomllib.loads(lockfile.decode())
    if lock.get("version") != 4:
        raise ValueError("the invariant workspace requires a version 4 Cargo.lock")
    for package in lock["package"]:
        source = package.get("source")
        if source == REGISTRY:
            pins.add((package["name"], package["version"], package["checksum"]))
        elif source is not None and not source.startswith("git+https://github.com/zraftz/"):
            raise ValueError(f"unsupported third-party Cargo source: {source}")
    return pins


def compose(args, scratch):
    raw_manifest = args.release_manifest.read_bytes()
    manifest = release_manifest(raw_manifest)
    destination = args.output
    destination.mkdir()
    qualification = revision(git(ROOT, "rev-parse", "--verify", "HEAD^{commit}").decode().strip())
    qualification_tree = tree_at(ROOT, qualification)
    copy_tree(ROOT, qualification_tree, destination)

    default_pins = json_file(destination / "components.json")
    commits = {**manifest["revisions"], "rafter-multiraft": revision(default_pins["rafter-multiraft"]["rev"])}
    components = {}
    qualification_aliases = set()
    approved = registry_pins((destination / "Cargo.lock").read_bytes())
    for repo, packages in sorted(PACKAGE_SOURCES.items()):
        commit = commits[repo]
        path = source_location(args.source_root, scratch, repo, commit)
        tree = tree_at(path, commit)
        approved.update(registry_pins(git(path, "show", f"{commit}:Cargo.lock")))
        upstream_manifest = tomllib.loads(git(path, "show", f"{commit}:Cargo.toml").decode())
        mapping = {}
        for name, source in sorted(packages.items()):
            target = f"crates/{name}"
            package_tree = tree if source == "." else tree_at(path, f"{commit}:{source}")
            copy_tree(path, package_tree, destination / target)
            package_manifest = tomllib.loads((destination / target / "Cargo.toml").read_text())
            qualification_aliases.update(
                inherited_qualification_aliases(package_manifest, upstream_manifest, qualification)
            )
            mapping[name] = {"source": source, "destination": target, "tree": package_tree}
        components[repo] = {"commit": commit, "tree": tree, "packages": mapping}
    workspace_manifest(destination, qualification, qualification_aliases)

    proposed = args.cargo_lock.read_bytes()
    if not registry_pins(proposed) <= approved:
        raise ValueError("composed Cargo.lock introduces an unpinned registry package")
    if any(package.get("source") not in (None, REGISTRY)
           for package in tomllib.loads(proposed.decode())["package"]):
        raise ValueError("composed Cargo.lock must use local paths for every owned crate")
    (destination / "Cargo.lock").write_bytes(proposed)
    if args.check_cargo:
        subprocess.run(["cargo", "metadata", "--format-version", "1", "--locked", "--offline"],
                       cwd=destination, stdout=subprocess.DEVNULL, check=True)
        if (destination / "Cargo.lock").read_bytes() != proposed:
            raise ValueError("Cargo changed the supplied lockfile")

    receipt = {
        "schema": 1,
        "qualification": {"commit": qualification, "tree": qualification_tree},
        "release_manifest": {"sha256": hashlib.sha256(raw_manifest).hexdigest(), "manifest": manifest},
        "components": components,
        "cargo_lock_sha256": hashlib.sha256(proposed).hexdigest(),
    }
    (destination / PROVENANCE).write_text(json.dumps(receipt, sort_keys=True, indent=2) + "\n")
    git(destination, "init", "--quiet", "--object-format=sha1")
    git(destination, "-c", "core.autocrlf=false", "-c", "core.filemode=true",
        "add", "--force", "--all")
    return git(destination, "write-tree").decode().strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release-manifest", type=Path, required=True)
    parser.add_argument("--cargo-lock", type=Path, required=True,
                        help="reviewed path-local workspace lockfile")
    parser.add_argument("--output", type=Path, required=True, help="new workspace directory")
    parser.add_argument("--source-root", type=Path, help="use existing sibling Git repositories")
    parser.add_argument("--check-cargo", action="store_true", help="require locked offline Cargo resolution")
    args = parser.parse_args()
    try:
        with tempfile.TemporaryDirectory(prefix="invariant-components-", dir=args.output.parent) as tmp:
            print(compose(args, Path(tmp)))
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"compose-invariant-source: {error}\n")


if __name__ == "__main__":
    main()
