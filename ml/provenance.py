"""Artifact provenance and runtime-compatibility enforcement.

A pickled scikit-learn pipeline is only valid under the library version that
created it. scikit-learn says so itself and raises `InconsistentVersionWarning`
on a mismatch, but a warning is easy to miss and what follows is worse: loading
succeeds, and the failure surfaces later as something like

    AttributeError: 'ColumnTransformer' object has no attribute
                    '_name_to_fitted_passthrough'

six frames inside sklearn, during a request. Nothing in that message tells the
operator that the real problem is a version skew between the deployed image and
the committed model.

This module closes that gap. `ml/train.py` writes a manifest next to the
artifacts recording what produced them; `ModelBundle` verifies that manifest
before loading anything and refuses to start on a mismatch, with a message that
names the fix.

Three classes of problem are caught:

* **compatibility** - the runtime scikit-learn differs from the training one,
  so the pickle cannot be trusted;
* **integrity** - an artifact's SHA-256 no longer matches the manifest, meaning
  a partial checkout, a corrupted download or a hand-edited file;
* **contract drift** - `ml/features.FEATURE_ORDER` has changed since training,
  so the model would silently receive columns in the wrong order.

Set `CREDITLENS_SKIP_ARTIFACT_CHECK=1` to bypass the check. That exists for
deliberate experimentation on a developer machine. It is never set in the
Dockerfile, in CI, or in any deployment manifest.
"""

import gzip
import hashlib
import json
import os
import platform
import re
import sys
import zlib

MANIFEST_NAME = "manifest.json"

#: Files a complete artifact directory must contain, in load order.
ARTIFACT_FILES = (
    "model.joblib",
    "threshold.json",
    "metrics.json",
    "fairness_report.json",
    "feature_baselines.json",
)

SKIP_ENV_VAR = "CREDITLENS_SKIP_ARTIFACT_CHECK"

#: scikit-learn does not guarantee pickle compatibility across minor releases,
#: so equality is enforced on MAJOR.MINOR. Patch releases are accepted.
PINNED_TO_MINOR = ("scikit-learn",)


class ArtifactError(RuntimeError):
    """Base class for every artifact problem detected before serving."""


class ArtifactMissingError(ArtifactError):
    """An expected artifact file or the manifest itself is absent."""


class ArtifactCompatibilityError(ArtifactError):
    """The runtime library versions cannot safely load these artifacts."""


class ArtifactIntegrityError(ArtifactError):
    """An artifact's contents changed after the manifest was written."""


class FeatureContractError(ArtifactError):
    """The feature schema drifted away from the one the model was trained on."""


#: Artifacts git may rewrite on checkout. Their hashes are taken over
#: newline-normalised bytes so the same content verifies on every platform.
TEXT_ARTIFACT_SUFFIXES = (".json",)


def sha256_file(path, chunk_size=1024 * 1024):
    """SHA-256 of an artifact, stable across platforms.

    Binary artifacts are streamed byte for byte. Text artifacts are normalised
    to LF first: git rewrites line endings on checkout, so a JSON file written
    on Windows and read on Linux is byte-different despite identical content.
    Hashing the raw bytes would make every manifest fail on the other platform
    - which is exactly what CI caught the first time this shipped.
    """
    if path.lower().endswith(TEXT_ARTIFACT_SUFFIXES):
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read().replace(b"\r\n", b"\n")).hexdigest()

    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def artifact_size(path):
    """Byte length as hashed - normalised for text artifacts, raw for binary."""
    if path.lower().endswith(TEXT_ARTIFACT_SUFFIXES):
        with open(path, "rb") as fh:
            return len(fh.read().replace(b"\r\n", b"\n"))
    return os.path.getsize(path)


def _version(package):
    try:
        from importlib.metadata import version

        return version(package)
    except Exception:  # pragma: no cover - only on a broken install
        return "unknown"


def runtime_versions():
    """Versions of everything that can affect whether a pickle loads."""
    return {
        "python": platform.python_version(),
        "scikit-learn": _version("scikit-learn"),
        "numpy": _version("numpy"),
        "pandas": _version("pandas"),
        "joblib": _version("joblib"),
    }


def _minor(version_string):
    parts = version_string.split(".")
    return ".".join(parts[:2]) if len(parts) >= 2 else version_string


_SKLEARN_STAMP = re.compile(rb"_sklearn_version.{0,8}?(\d+\.\d+\.\d+)", re.DOTALL)


def pickled_sklearn_version(model_path):
    """The scikit-learn version recorded *inside* the pickle, or None.

    scikit-learn writes `_sklearn_version` into each estimator's pickled state
    and pops it again in `__setstate__`, so a loaded object no longer carries
    it - reading the file is the only way to recover it.

    The stream is scanned as bytes rather than unpickled: this runs before the
    compatibility check has passed, and unpickling to read metadata would both
    execute the payload and risk the very crash this module exists to prevent.
    """
    try:
        with open(model_path, "rb") as fh:
            blob = fh.read()
    except OSError:
        return None

    for decode in (lambda b: b, zlib.decompress, gzip.decompress):
        try:
            candidate = decode(blob)
        except Exception:  # noqa: BLE001 - any codec failure just means "not this one"
            continue
        found = sorted({m.group(1).decode() for m in _SKLEARN_STAMP.finditer(candidate)})
        if found:
            # Every estimator in one pipeline is stamped by the same process.
            return found[0]
    return None


def build_manifest(artifact_dir, feature_order, *, seed=None, dataset_rows=None,
                   model_class=None, app_version=None, trained_at=None,
                   sklearn_version=None):
    """Describe an artifact directory: what made it, and what it contains."""
    versions = runtime_versions()
    if sklearn_version:
        versions["scikit-learn"] = sklearn_version

    checksums = {}
    for name in ARTIFACT_FILES:
        path = os.path.join(artifact_dir, name)
        if not os.path.isfile(path):
            raise ArtifactMissingError(f"cannot build manifest: {path} does not exist")
        checksums[name] = {"sha256": sha256_file(path), "bytes": artifact_size(path)}

    return {
        "schema_version": 1,
        "app_version": app_version,
        "trained_at": trained_at,
        "training_seed": seed,
        "dataset_rows": dataset_rows,
        "model_class": model_class,
        "versions": versions,
        "feature_order": list(feature_order),
        "artifacts": checksums,
    }


def write_manifest(artifact_dir, manifest):
    """Write ``manifest.json`` into ``artifact_dir`` and return its path."""
    path = os.path.join(artifact_dir, MANIFEST_NAME)
    with open(path, "w") as fh:
        json.dump(manifest, fh, indent=2, sort_keys=False)
        fh.write("\n")
    return path


def read_manifest(artifact_dir):
    """Load ``manifest.json``.

    Raises:
        ArtifactMissingError: if it is absent or unreadable.
    """
    path = os.path.join(artifact_dir, MANIFEST_NAME)
    if not os.path.isfile(path):
        raise ArtifactMissingError(
            f"{path} is missing. The artifacts in {artifact_dir} have no recorded "
            "provenance, so they cannot be verified. Retrain with "
            "`python ml/train.py --data data/borrowers.csv --seed 42`."
        )
    try:
        with open(path) as fh:
            return json.load(fh)
    except json.JSONDecodeError as error:
        raise ArtifactMissingError(f"{path} is not valid JSON: {error}") from error


def check_versions(manifest):
    """Compare the recorded training versions against this runtime.

    Returns a list of human-readable problems; empty means compatible.
    """
    recorded = manifest.get("versions", {})
    current = runtime_versions()
    problems = []
    for package in PINNED_TO_MINOR:
        want, have = recorded.get(package), current.get(package)
        if not want or not have:
            continue
        if _minor(want) != _minor(have):
            problems.append(
                f"{package}: artifacts were built with {want}, this runtime has {have}"
            )
    return problems


def check_integrity(artifact_dir, manifest):
    """Verify every artifact still hashes to what the manifest recorded."""
    problems = []
    for name, expected in manifest.get("artifacts", {}).items():
        path = os.path.join(artifact_dir, name)
        if not os.path.isfile(path):
            problems.append(f"{name}: missing from {artifact_dir}")
            continue
        actual = sha256_file(path)
        if actual != expected.get("sha256"):
            problems.append(
                f"{name}: SHA-256 is {actual[:12]}…, manifest expects "
                f"{str(expected.get('sha256'))[:12]}…"
            )
    return problems


def check_feature_contract(manifest, feature_order):
    """Verify the live feature schema still matches the trained one."""
    recorded = list(manifest.get("feature_order", []))
    current = list(feature_order)
    if recorded == current:
        return []
    missing = [name for name in recorded if name not in current]
    added = [name for name in current if name not in recorded]
    if missing or added:
        detail = []
        if missing:
            detail.append(f"removed since training: {', '.join(missing)}")
        if added:
            detail.append(f"added since training: {', '.join(added)}")
        return [f"feature schema changed ({'; '.join(detail)})"]
    return [f"feature order changed: trained on {recorded}, runtime has {current}"]


def verify(artifact_dir, feature_order, *, strict=True):
    """Validate an artifact directory before anything is loaded from it.

    Args:
        artifact_dir: Directory holding the artifacts and their manifest.
        feature_order: The live `ml.features.FEATURE_ORDER`.
        strict: When False, only presence is checked. Used by tooling that
            deliberately inspects incompatible artifacts.

    Returns:
        The manifest dict.

    Raises:
        ArtifactMissingError, ArtifactCompatibilityError, ArtifactIntegrityError,
        FeatureContractError: with a message naming the remedy.
    """
    if os.environ.get(SKIP_ENV_VAR) == "1":
        strict = False

    manifest = read_manifest(artifact_dir)

    missing = [
        name for name in ARTIFACT_FILES
        if not os.path.isfile(os.path.join(artifact_dir, name))
    ]
    if missing:
        raise ArtifactMissingError(
            f"artifact directory {artifact_dir} is incomplete: {', '.join(missing)}. "
            "Retrain with `python ml/train.py --data data/borrowers.csv --seed 42`."
        )

    if not strict:
        return manifest

    version_problems = check_versions(manifest)
    if version_problems:
        raise ArtifactCompatibilityError(
            "the committed model cannot be loaded safely by this runtime.\n  "
            + "\n  ".join(version_problems)
            + "\nFix it in one of two ways:\n"
            "  1. match the pinned environment:  pip install -r requirements.txt\n"
            "  2. rebuild the artifacts here:    python data/generate_data.py "
            "--n 20000 --seed 42 --out data/borrowers.csv && "
            "python ml/train.py --data data/borrowers.csv --seed 42\n"
            f"To bypass this check deliberately, set {SKIP_ENV_VAR}=1 "
            "(unsupported: scoring results may be silently wrong)."
        )

    integrity_problems = check_integrity(artifact_dir, manifest)
    if integrity_problems:
        raise ArtifactIntegrityError(
            "artifact contents do not match the manifest:\n  "
            + "\n  ".join(integrity_problems)
            + "\nThis usually means an incomplete checkout or a hand-edited file. "
            "Restore the artifacts with `git checkout -- ml/artifacts` or retrain."
        )

    contract_problems = check_feature_contract(manifest, feature_order)
    if contract_problems:
        raise FeatureContractError(
            "ml/features.py no longer matches the trained model:\n  "
            + "\n  ".join(contract_problems)
            + "\nThe model would receive the wrong columns. Retrain with "
            "`python ml/train.py --data data/borrowers.csv --seed 42`."
        )

    return manifest


def summary(manifest):
    """Compact provenance block for /api/health and the model dashboard."""
    versions = manifest.get("versions", {})
    return {
        "app_version": manifest.get("app_version"),
        "trained_at": manifest.get("trained_at"),
        "training_seed": manifest.get("training_seed"),
        "dataset_rows": manifest.get("dataset_rows"),
        "model_class": manifest.get("model_class"),
        "trained_with": {
            "python": versions.get("python"),
            "scikit-learn": versions.get("scikit-learn"),
            "numpy": versions.get("numpy"),
        },
        "running_with": {
            "python": platform.python_version(),
            "scikit-learn": _version("scikit-learn"),
            "numpy": _version("numpy"),
        },
        "model_sha256": manifest.get("artifacts", {}).get("model.joblib", {}).get("sha256"),
    }


def _cli():  # pragma: no cover - exercised via CI, not the unit tests
    """`python -m ml.provenance` - verify artifacts and print the manifest."""
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from ml.features import FEATURE_ORDER

    artifact_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "artifacts")
    try:
        manifest = verify(artifact_dir, FEATURE_ORDER)
    except ArtifactError as error:
        print(f"ARTIFACT CHECK FAILED\n{error}", file=sys.stderr)
        return 1
    print(json.dumps(summary(manifest), indent=2))
    print("\nartifact check passed")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_cli())
