import argparse
import asyncio
import getpass

from app.core.config import get_settings
from app.db.session import create_engine_and_factory
from app.models.security import UserRole
from app.services.auth import AuthenticationService, UserAlreadyExistsError


async def create_user(email: str, role: UserRole) -> None:
    password = getpass.getpass("Password (minimum 12 characters): ")
    confirmation = getpass.getpass("Confirm password: ")
    if password != confirmation:
        raise SystemExit("Passwords do not match.")
    settings = get_settings()
    engine, session_factory = create_engine_and_factory(settings.database_url)
    try:
        async with session_factory() as session:
            user = await AuthenticationService(session, settings).create_user(
                email,
                password,
                role,
            )
    except UserAlreadyExistsError as exc:
        raise SystemExit("A user with that email already exists.") from exc
    finally:
        await engine.dispose()
    print(f"Created {user.role.value} user {user.email} ({user.id}).")


def main() -> None:
    parser = argparse.ArgumentParser(description="Administrative maintenance commands.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    create = subparsers.add_parser("create-user", help="Create an initial user.")
    create.add_argument("--email", required=True)
    create.add_argument(
        "--role",
        choices=[role.value for role in UserRole],
        default=UserRole.ADMIN.value,
    )
    args = parser.parse_args()
    if args.command == "create-user":
        asyncio.run(create_user(args.email, UserRole(args.role)))


if __name__ == "__main__":
    main()
