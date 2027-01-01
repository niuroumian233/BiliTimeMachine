"""Match removable volumes by filesystem UUID, never by display name alone."""

import os
import plistlib
import stat
import subprocess
from functools import lru_cache
from pathlib import Path


def directory_link(path):
    """Windows junctions redirect directory access but are not symbolic links."""
    if os.name != "nt":
        return path.is_symlink()
    try:
        info = path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    return stat.S_ISLNK(info.st_mode) or info.st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT


def disk_info(target):
    try:
        out = subprocess.run(
            ["/usr/sbin/diskutil", "info", "-plist", str(target)],
            timeout=5,
            capture_output=True,
            check=True,
        )
        return plistlib.loads(out.stdout)
    except (
        OSError,
        subprocess.SubprocessError,
        ValueError,
        plistlib.InvalidFileException,
    ):
        return {}


@lru_cache(maxsize=2)
def internal_disk(mount):
    return disk_info(mount)


def windows_guid(drive):
    import ctypes

    result = ctypes.create_unicode_buffer(128)
    if ctypes.windll.kernel32.GetVolumeNameForVolumeMountPointW(str(drive), result, len(result)):
        return result.value
    return None


def windows_drives():
    import ctypes

    mask = ctypes.windll.kernel32.GetLogicalDrives()
    return [Path(chr(65 + i) + ":/") for i in range(26) if mask & (1 << i)]


def volume(root):
    try:
        if not root.is_dir():
            return {}
        if os.name == "nt":
            guid = windows_guid(root.anchor)
            if not guid:
                return {}
            return {
                "volume_name": root.drive,
                "volume_uuid": guid,
                "relative": str(root.relative_to(root.anchor)),
            }
        mount = root
        while mount.parent != mount and not os.path.ismount(mount):
            mount = mount.parent
        # APFS firmlinks put the user's home on the Data volume.
        data = Path("/System/Volumes/Data")
        if mount == Path("/") and data.is_dir() and data.stat().st_dev == root.stat().st_dev:
            mount = data
        info = internal_disk(mount) if mount in (data, Path("/")) else disk_info(mount)
        result = {
            "volume_name": info.get("VolumeName") or mount.name or None,
            "volume_uuid": info.get("VolumeUUID"),
        }
        if mount.parent == Path("/Volumes") and result["volume_uuid"]:
            result["relative"] = str(root.relative_to(mount))
        return result
    except (OSError, ValueError):
        return {}


def mounted_path(root, saved):
    if "relative" not in saved or not saved.get("volume_uuid"):
        return root
    if os.name == "nt":
        for drive in windows_drives():
            if windows_guid(drive) == saved["volume_uuid"]:
                try:
                    # A registered library must not silently follow a new junction.
                    candidate = drive / saved["relative"]
                    path = candidate.resolve(strict=True)
                    if path == candidate and path.is_relative_to(drive) and path.is_dir():
                        return path
                except (OSError, RuntimeError):
                    continue
        return None
    info = disk_info(saved["volume_uuid"])
    mount = Path(info.get("MountPoint") or "")
    if info.get("VolumeUUID") != saved["volume_uuid"] or mount.parent != Path("/Volumes"):
        return None
    try:
        new = (mount / saved["relative"]).resolve(strict=True)
        if new.is_relative_to(mount) and new.is_dir() and new.stat().st_dev == mount.stat().st_dev:
            return new
    except (OSError, RuntimeError):
        pass
    return None
