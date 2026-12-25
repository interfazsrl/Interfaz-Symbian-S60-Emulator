import re
import tomllib
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from studio_product import nokiaCode

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / ".local"


def modelFolder(engine):
    """Local board definitions supplement the bundled Qembian models."""
    if engine in ("nokia-3250-rm38", "nokia-n93-rm55"):
        return ROOT / "guest" / engine
    return ROOT / "vendor" / "qembian" / "models" / engine


# Qembian checks the extracted image hashes, including ROFS2. Its broad
# discovery globs can otherwise admit files that the build will reject.
# These are the matching input sets from vendor/qembian/README.md.
_REQUIRED_IMAGES = {
    ("RM-320", "35.0.001"): {
        "core": "RM-320_35.0.001_PR.C0R",
        "rofx": "RM-320_35.0.001_PR.v13",
    },
    ("RM-132", "3.0717.1.4.1"): {
        "core": "N73_3.0717.1.4.1_western_C00_PRD_cc.fpsx",
        "rofx": "N73_rofx_3.0717.1.4.1_PRD.V16",
    },
    ("RM-356", "31.0.101"): {
        "core": "RM-356_31.0.101_prd.core.C00",
        "rofs2": "RM-356_31.0.101_prd.rofs2.V05",
        "rofs3": "RM-356_31.0.101_C01_prd.rofs3.fpsx",
    },
}


def _uploadName(mask, name):
    """Keep the profile's literal casing for Linux and preserve variant fields."""
    if "/" in name or "\\" in name:
        return None
    pattern = re.escape(mask).replace(r"\*", "(.*?)").replace(r"\?", "(.)")
    hit = re.fullmatch(pattern, name, re.IGNORECASE | re.ASCII)
    if not hit:
        return None
    fields = iter(hit.groups())

    def replacePlaceholder(_):
        return next(fields)

    return re.sub(r"[?*]", replacePlaceholder, mask)


@dataclass(frozen=True)
class Phone:
    title: str
    code: str
    edition: str
    engine: str = ""
    version: str = ""
    size: tuple = (240, 320)
    touch: bool = False
    experimental: bool = False
    legacy: tuple = ()
    template: "Phone | None" = None

    @property
    def displayName(self):
        if self.template and (not nokiaCode(self.code) or " " in self.title):
            return self.title
        return "Nokia " + self.title

    @property
    def boardCode(self):
        if self.template:
            return self.template.code
        else:
            return self.code

    @property
    def codePattern(self):
        """A literal product prefix with the separators used in firmware names."""
        return r"[-_ ]?".join(re.escape(part) for part in self.code.lower().split("-"))

    @property
    def profileId(self):
        if self.template:
            profilePrefix = "su"
        else:
            profilePrefix = "s"
        return profilePrefix + self.code.lower().replace("-", "")

    @property
    def skin(self):
        return DATA / "skins" / (self.profileId + ".json")

    @property
    def state(self):
        return DATA / "profiles" / (self.profileId + ".json")

    @property
    def files(self):
        from . import early_import

        if self.template:
            return [(self.example(name), optional) for name, optional in self.template.files]
        if early_import.handles(self):
            return early_import.files(self)
        if self.legacy:
            return [(firmwareFile, False) for firmwareFile in self.legacy]
        if not self.engine:
            return []
        path = modelFolder(self.engine) / "firmware" / self.version / "firmware.toml"
        firmware = tomllib.loads(path.read_text(encoding="utf-8"))["firmware"]
        required = _REQUIRED_IMAGES.get((self.code, self.version), {})
        result = []
        for field in firmware["files"]:
            role = field["role"]
            if role in required:
                result.append((required[role], False))
            else:
                # Only a basename is sent to the engine, regardless of how
                # the source path is written in a profile.
                mask = PureWindowsPath(field["glob"]).name
                result.append((mask, bool(field.get("optional"))))
        return result

    def example(self, name):
        """Adapt the template's Phoenix filename examples, never the input files."""
        if not self.template:
            return name
        if "  or  " in name:
            return "  or  ".join(self.example(choice) for choice in name.split("  or  "))
        old = self.template
        for prefix, replacement in (
            (old.code, self.code),
            (old.code.replace("-", ""), self.code.replace("-", "")),
            (old.title, self.code),
        ):
            if name.casefold().startswith(prefix.casefold()):
                return replacement + name[len(prefix) :]
        # Older 7650 packs abbreviate NHL-2NA to NHL2.
        if old.engine == "nokia7650" and name.upper().startswith("NHL2"):
            return self.code.replace("-", "") + name[4:]
        return name

    def match(self, files):
        from .variants import match

        return match(self, files)

    def stockMatch(self, files):
        # Only route known inputs to the original board and persistent drives.
        if self.template:
            raise ValueError("Custom profiles use their own firmware and drives.")
        profile = self.files
        if not profile:
            raise ValueError("No emulation profile for this model.")
        files = [Path(sourcePath) for sourcePath in files]
        pairs = []
        requirement = f"{self.code} requires firmware {self.version}."
        for mask, optional in profile:
            matches = []
            for sourcePath in files:
                name = _uploadName(mask, sourcePath.name)
                if name:
                    matches.append((sourcePath, name))
            if not matches and optional:
                continue
            if len(matches) != 1:
                raise ValueError(f"{requirement} Select exactly one file matching {mask}.")
            sourcePath, name = matches[0]
            if not self.legacy and mask.partition("_")[2].startswith("*_"):
                # For the active wildcard profiles the version is the field
                # immediately following the device code, before any pack ID.
                # Qembian's tests/flashbench_test.py uses this specific
                # separately versioned N95 8GB UDA with the 35.0.001 core.
                stockUda = (
                    self.code == "RM-320"
                    and self.version == "35.0.001"
                    and name.lower() == "rm320_31.0.002_025_xxx_u01_uda.fpsx"
                )
                if name.partition("_")[2].partition("_")[0] != self.version and not stockUda:
                    raise ValueError(f"{requirement} Incompatible file: {sourcePath.name}.")
            try:
                valid = sourcePath.is_file() and 1 <= sourcePath.stat().st_size <= 1073741824
            except OSError:
                valid = False
            if not valid or sourcePath.suffix.lower() in (".rpl", ".pm"):
                raise ValueError(
                    f"Cannot import {sourcePath.name}. Select a nonempty firmware file up to 1 GiB."
                )
            pairs.append((sourcePath, name))
        if {sourcePath for sourcePath, _ in pairs} != set(files):
            raise ValueError(f"{requirement} Select only the files listed for this model.")
        return pairs


DEFAULT_PHONE = Phone("N95 8GB", "RM-320", "S60 3rd FP1", "nokia-n95-8gb-rm320", "35.0.001")
PHONES = [
    DEFAULT_PHONE,
    Phone(
        "6600",
        "NHL-10",
        "S60 2nd",
        "nokia6600",
        "5.53.0",
        (176, 208),
        legacy=("NHL105530.C1", "NHL105530.26"),
    ),
    Phone(
        "N70",
        "RM-84",
        "S60 2nd FP3",
        "nokian70",
        "5.1003.3.0.1",
        (176, 208),
        legacy=("RM84_51003301.C0", "RM84_51003301.V05"),
    ),
    Phone("N73", "RM-132", "S60 3rd", "nokia-n73-rm132", "3.0717.1.4.1"),
    Phone("N95", "RM-159", "S60 3rd FP1", "nokia-n95-rm159", "35.0.002", experimental=True),
    Phone(
        "E71",
        "RM-346",
        "S60 3rd FP1",
        "nokia-e71-rm346",
        "300.21.012",
        (320, 240),
        experimental=True,
    ),
    Phone(
        "5800 XpressMusic", "RM-356", "S60 5th", "nokia-5800-rm356", "31.0.101", (360, 640), True
    ),
    Phone(
        "808 PureView", "RM-807", "Belle FP2", "nokia-808-rm807", "113.010.1508", (360, 640), True
    ),
    Phone(
        "N-Gage",
        "NEM-4",
        "S60 1st",
        "ngage",
        "4.03",
        (176, 208),
        legacy=("nem440.3c1", "nem440.326"),
    ),
    Phone(
        "N-Gage QD",
        "RH-29",
        "S60 1st",
        "ngageqd",
        "4.10",
        (176, 208),
        legacy=("RH2941.0C1", "RH2941.026"),
    ),
    Phone("3250", "RM-38", "S60 3rd", "nokia-3250-rm38", "04.60", (176, 208), experimental=True),
    Phone("N93", "RM-55", "S60 3rd", "nokia-n93-rm55", "11.0.034", experimental=True),
    Phone(
        "3650",
        "NHL-8",
        "S60 1st",
        "nokia3650",
        "4.17",
        (176, 208),
        legacy=("NHL83041.7C1", "NHL83041.726"),
    ),
    Phone(
        "6630",
        "RM-1",
        "S60 2nd FP2",
        "nokia6630",
        "6.03.40",
        (176, 208),
        experimental=True,
        legacy=("RM1_6.050340_B4.C0R", "RM1_6.050340.v27"),
    ),
    Phone(
        "7650",
        "NHL-2NA",
        "S60 1st",
        "nokia7650",
        "5.06",
        (176, 208),
        legacy=("NHL23250.6C1", "NHL23250.677"),
    ),
    Phone(
        "E72", "RM-530", "S60 3rd FP2", "nokia-e72-rm530", "091.003", (320, 240), experimental=True
    ),
]


# The list, row painter and thumbnail cache all use these same indices.
def sortKey(phone):
    titleParts = []
    for part in re.split(r"(\d+)", phone.title.casefold()):
        if part.isdecimal():
            titleParts.append(int(part))
        else:
            titleParts.append(part)
    return tuple(titleParts), phone.code


PHONES.sort(key=sortKey)
BUILTINS = tuple(PHONES)
