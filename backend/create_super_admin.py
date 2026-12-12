"""CLI helper to create or promote a production Super Admin account safely without hardcoded passwords."""

from __future__ import annotations

import getpass
import sys
import uuid

from backend.db import adapt_jsonb, db
from backend.security import hash_password


def main() -> None:
    email = input("Super Admin Email: ").strip().lower()
    if "@" not in email:
        print("Invalid email address.", file=sys.stderr)
        sys.exit(1)
    full_name = input("Full Name [مدير النظام - SHANZA]: ").strip() or "مدير النظام - SHANZA"
    phone = input("Phone (optional): ").strip() or None
    password = getpass.getpass("Password (min 12 chars): ")
    if len(password) < 12:
        print("Password must be at least 12 characters for production super_admin.", file=sys.stderr)
        sys.exit(1)
    confirm = getpass.getpass("Confirm Password: ")
    if password != confirm:
        print("Passwords do not match.", file=sys.stderr)
        sys.exit(1)

    pw_hash = hash_password(password)
    existing = db.query_one("SELECT id::text FROM auth.users WHERE lower(email) = %s LIMIT 1", (email,))
    uid = existing["id"] if existing else str(uuid.uuid4())
    app_meta = {"role": "super_admin", "provider": "email", "providers": ["email"]}
    user_meta = {"full_name": full_name, "phone": phone}

    with db.transaction(actor_id=uid) as conn:
        if existing:
            conn.execute(
                """
                UPDATE auth.users
                SET encrypted_password = %s,
                    raw_app_meta_data = COALESCE(raw_app_meta_data, '{}'::jsonb) || %s,
                    updated_at = NOW()
                WHERE id = %s
                """,
                (pw_hash, adapt_jsonb(app_meta), uid),
            )
        else:
            conn.execute(
                """
                INSERT INTO auth.users (id, email, phone, encrypted_password, raw_app_meta_data, raw_user_meta_data)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (uid, email, phone, pw_hash, adapt_jsonb(app_meta), adapt_jsonb(user_meta)),
            )
        conn.execute(
            """
            INSERT INTO public.profiles (id, email, full_name, phone, role, is_blocked)
            VALUES (%s, %s, %s, %s, 'super_admin', false)
            ON CONFLICT (id) DO UPDATE SET
              role = 'super_admin',
              full_name = EXCLUDED.full_name,
              phone = COALESCE(EXCLUDED.phone, public.profiles.phone),
              is_blocked = false,
              updated_at = NOW()
            """,
            (uid, email, full_name, phone),
        )
    print(f"Super Admin ready: {email} (id={uid})")


if __name__ == "__main__":
    main()
