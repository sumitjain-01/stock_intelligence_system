"""
Create the first admin login, or reset a forgotten one. The password is typed, never shown.

    python3 -m mis.manage sumit
"""

import getpass
import sys

from mis import db, users


def main():
    if len(sys.argv) != 2:
        sys.exit("Usage: python3 -m mis.manage <user name>")
    name = users.clean_name(sys.argv[1])
    password = getpass.getpass(f"New password for {name} (at least {users.MIN_PASSWORD} characters): ")
    if password != getpass.getpass("Type it again: "):
        sys.exit("The two passwords do not match. Nothing changed.")
    with db.connect(write=True) as con:
        if con.execute("SELECT 1 FROM users WHERE name=?", (name,)).fetchone():
            users.set_password(con, name, password, must_change=False)
            con.execute("UPDATE users SET active=1, role='admin' WHERE name=?", (name,))
        else:
            users.create(con, name, "admin", password, must_change=False)
        db.log(con, "terminal", "set admin login", name)
    print(f"Done. {name} can sign in as admin.")


if __name__ == "__main__":
    try:
        main()
    except ValueError as e:
        sys.exit(str(e))
