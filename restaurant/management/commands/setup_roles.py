from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand
from django.db import transaction

User = get_user_model()

ROLE_GROUPS = ["Admin", "Manager", "Cashier", "Kitchen"]


class Command(BaseCommand):
    help = "Idempotently create BistroOps RBAC role groups (Admin, Manager, Cashier, Kitchen) and demo role accounts."

    @transaction.atomic
    def handle(self, *args, **options):
        groups = {}
        for name in ROLE_GROUPS:
            grp, created = Group.objects.get_or_create(name=name)
            groups[name] = grp
            if created:
                self.stdout.write(self.style.SUCCESS(f"  Created group: {name}"))

        # Assign existing default accounts to their explicit groups
        for username, role in (("admin", "Admin"), ("manager", "Manager")):
            user = User.objects.filter(username=username).first()
            if user:
                user.groups.add(groups[role])

        # Create Cashier and Kitchen demo accounts (non-superuser, non-admin-panel)
        demo_accounts = [
            ("cashier", "cashier123", "cashier@bistroops.local", "Cashier", False),
            ("chef", "chef123", "chef@bistroops.local", "Kitchen", False),
        ]
        for username, password, email, role, is_staff in demo_accounts:
            user, created = User.objects.get_or_create(
                username=username,
                defaults={
                    "email": email,
                    "is_staff": is_staff,
                    "is_superuser": False,
                    "first_name": role,
                },
            )
            if created:
                user.set_password(password)
                user.save()
                self.stdout.write(self.style.SUCCESS(f"  Created {role} user: {username} / {password}"))
            user.groups.add(groups[role])

        self.stdout.write(self.style.SUCCESS("RBAC role groups and demo accounts are ready."))
