"""Container entrypoint: make data/ writable, then run the command as the unprivileged user.

A platform's persistent disk (Render's, for one) may be mounted owned by root, which the app's
user couldn't write to. Started as root, this hands data/ to that user and drops root before
running anything else; started as another user already (`docker run --user`), it only runs the
command. The server itself never runs as root.
"""

import os
import pwd
import sys

DATA = os.environ.get("EL_DATA_DIR", "").strip() or "/app/data"
USER = "evidenceloop"


def main() -> None:
    command = sys.argv[1:]
    if not command:
        sys.exit("usage: entrypoint.py <command> [args...]")
    if os.getuid() == 0:
        user = pwd.getpwnam(USER)
        os.makedirs(DATA, exist_ok=True)
        if os.stat(DATA).st_uid != user.pw_uid:  # first start on a new disk: hand it over
            for root, dirs, files in os.walk(DATA):
                for name in [root, *(os.path.join(root, n) for n in dirs + files)]:
                    os.lchown(name, user.pw_uid, user.pw_gid)
        os.setgroups([])
        os.setgid(user.pw_gid)
        os.setuid(user.pw_uid)
        os.environ["HOME"] = user.pw_dir
        os.environ["USER"] = USER
    os.execvp(command[0], command)


if __name__ == "__main__":
    main()
