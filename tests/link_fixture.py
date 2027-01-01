"""Create a real redirect even on Windows without symlink privileges."""


def make_link(link, target):
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
        import _winapi

        # Junctions are directory-only. Point file fixtures at their parent.
        directory = target if target.is_dir() else target.parent
        _winapi.CreateJunction(str(directory), str(link))
