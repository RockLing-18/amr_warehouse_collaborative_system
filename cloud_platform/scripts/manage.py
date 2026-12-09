"""Operational CLI. Run from cloud_platform/server with PYTHONPATH=. or via manage.py wrapper."""
import argparse
import json

from amr_cloud.config import get_settings
from amr_cloud.db import Database, Warehouse
from amr_cloud.services.enrollment import EnrollmentService
from amr_cloud.timeutil import iso


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    token = sub.add_parser("enroll-token", help="issue a one-warehouse enrollment token")
    token.add_argument("warehouse_id")
    token.add_argument("--label", default="bootstrap")
    token.add_argument("--days", type=int, default=30)
    args = parser.parse_args()
    settings = get_settings()
    db = Database(settings)
    service = EnrollmentService(db, settings)
    if args.command == "enroll-token":
        value = service.create_token(args.warehouse_id, args.label, args.days)
        print(json.dumps({"warehouse_id": args.warehouse_id, "enrollment_token": value,
                          "expires_in_days": args.days, "created_at": iso()}, ensure_ascii=False, indent=2))
        print("Store this token securely; it will not be shown again.")


if __name__ == "__main__":
    main()
