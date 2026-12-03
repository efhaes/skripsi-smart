"""
Seed data Karyawan + akun login (35 karyawan tambahan).

Letak file:
    rama_cipta_mandiri/management/commands/seed_karyawan.py

Cara pakai:
    python manage.py seed_karyawan

Akun:
- Username ditulis eksplisit di DATA_KARYAWAN (huruf besar/kecil dan spasi dipertahankan).
- Password akun baru = karyawan12345

Aman dijalankan berulang kali (idempotent): karyawan/akun yang sudah ada tidak diduplikasi.
"""
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from ...models import Karyawan


PASSWORD = "karyawan12345"

# (nama, jabatan, username)
DATA_KARYAWAN = [
    ("Adhi Tata Praditya", "Operator", "adhi"),
    ("Afi Hidayat", "Operator", "Afi"),
    ("Agung Nugroho", "Operator", "agung"),
    ("Ahmad Joizy", "Operator", "Joizy"),
    ("Amelia Efata", "Operator", "amel"),
    ("Aprikhatun", "Operator", "Aprikhatun"),
    ("Ardy Abeck", "Operator", "ardy"),
    ("Azahra", "Operator", "Azahra"),
    ("Azami Zaidah", "Operator", "azmi"),
    ("Daffa Ramadhan", "Operator", "daffa"),
    ("Dio Fachmi", "Operator", "dio"),
    ("Elang Ari Prakoso", "Operator", "Ari"),
    ("Faishal Abdi Nugraha", "Operator", "abdi"),
    ("Fikri Dwi Kuncoro", "Operator", "fikri"),
    ("Galih Prakas", "Operator", "galih"),
    ("Hernan Montela Simbolong", "Operator", "Hernan"),
    ("Imanuel Manurung", "Operator", "manurung"),
    ("Komarudin", "Operator", "Komarudin"),
    ("Muhammad Alghi fahri", "Operator", "Alghi"),
    ("Muhammad Farhan", "Operator", "farhan"),
    ("Muhidin", "Operator", "Muhidin"),
    ("Nadifah Qholbi", "Operator", "nadifah"),
    ("Naseka", "Operator", "Naseka"),
    ("Nia Adelia", "Operator", "Nia Adelia"),
    ("Pajar Aria Bagja Hartadi", "Operator", "pajar"),
    ("Qori Argodj", "Operator", "qori"),
    ("Rachmat Wiwaha", "Operator", "Rachmat Wiwaha"),
    ("Rahmat Ramadhan", "Operator", "Rahmat Ramadhan"),
    ("Raka Fernando", "Operator", "raka"),
    ("Salsabila Ardani", "Operator", "Salsabila Ardani"),
    ("Septian Raharjo", "Operator", "Septian"),
    ("Siti Nurkholisah", "Operator", "sitinur"),
    ("Surya Buana", "Operator", "Surya"),
    ("Tania", "Operator", "Tania"),
    ("Wagiati", "Operator", "Wagiati"),
]


class Command(BaseCommand):
    help = "Seed data Karyawan + akun login"

    @transaction.atomic
    def handle(self, *args, **options):
        label_to_key = {label: key for key, label in Karyawan.JABATAN_CHOICES}
        dibuat, akun_baru = 0, []

        for nama, jabatan_label, username in DATA_KARYAWAN:
            jabatan = label_to_key[jabatan_label]

            obj, is_created = Karyawan.objects.get_or_create(
                nama=nama,
                defaults={"jabatan": jabatan, "aktif": True},
            )
            dibuat += is_created

            if obj.user_id is None:
                if User.objects.filter(username=username).exists():
                    raise CommandError(
                        f"Username '{username}' sudah dipakai (untuk {nama}). "
                        "Semua perubahan dibatalkan."
                    )
                obj.user = User.objects.create_user(
                    username=username,
                    password=PASSWORD,
                    first_name=nama[:150],
                )
                obj.save(update_fields=["user"])
                akun_baru.append((username, nama))

        self.stdout.write(self.style.SUCCESS(
            f"Selesai: {dibuat} karyawan baru, {len(akun_baru)} akun baru "
            f"(total data: {len(DATA_KARYAWAN)})."
        ))
        for username, nama in akun_baru:
            self.stdout.write(f"  {username:<18} <- {nama}")
        if akun_baru:
            self.stdout.write(f"Password akun baru: {PASSWORD}")