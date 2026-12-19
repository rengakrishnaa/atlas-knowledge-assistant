"""Import one explicitly selected Drive binary through normal Atlas permissions."""

import argparse
import getpass
import re
import httpx
import google.auth
from google.auth.transport.requests import AuthorizedSession


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("file_id")
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--email", required=True)
    parser.add_argument("--audience", required=True)
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    args = parser.parse_args()
    if not re.fullmatch("[a-zA-Z0-9_-]+", args.file_id):
        parser.error("Invalid Drive ID")
    if args.url != "http://127.0.0.1:8080" and not args.url.startswith("https://"):
        parser.error("Use HTTPS")
    credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/drive.readonly"])
    drive = AuthorizedSession(credentials)
    url = "https://www.googleapis.com/drive/v3/files/" + args.file_id
    r = drive.get(url, params={"fields": "name,size", "supportsAllDrives": "true"}, timeout=20)
    r.raise_for_status()
    info = r.json()
    if (
        not info["name"].lower().endswith((".txt", ".pdf", ".docx"))
        or int(info.get("size", 0)) > 10485760
    ):
        parser.error("Select a supported file up to 10 MB")
    name = args.file_id + "-" + info["name"]
    print("Import", name, "into", args.workspace, "for", args.audience)
    if input("Drive permissions will not transfer. Type IMPORT to proceed: ") != "IMPORT":
        return
    with httpx.Client(base_url=args.url + "/api/", timeout=30) as api:
        login = api.post(
            "auth/login",
            json={
                "slug": args.workspace,
                "email": args.email,
                "password": getpass.getpass("Atlas password: "),
            },
        )
        login.raise_for_status()
        file = drive.get(url, params={"alt": "media", "supportsAllDrives": "true"}, timeout=30)
        file.raise_for_status()
        result = api.post(
            "documents",
            headers={"Authorization": "Bearer " + login.json()["token"]},
            files={"file": (name, file.content)},
            data={"dept": args.audience},
        )
        result.raise_for_status()
        print(result.json()["state"])


if __name__ == "__main__":
    main()
