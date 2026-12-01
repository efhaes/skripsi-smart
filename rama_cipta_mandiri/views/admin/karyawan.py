from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.contrib.auth.models import User
from django.db import transaction, IntegrityError

from ...decorators import superuser_required
from ...models import Karyawan
from ...forms import KaryawanForm

# ============================================================
# CRUD KARYAWAN (+ AKUN LOGIN)
# Karyawan tidak pernah dihapus permanen, hanya dinonaktifkan.
# ============================================================


def _cek_akun_login(form, karyawan=None):
    """
    Validasi tambahan untuk username & password akun login.
    Kesalahan ditambahkan ke form, sehingga tampil sebagai pesan
    di bawah field (bukan halaman error Django).
    """
    username = form.cleaned_data.get('username')
    password = form.cleaned_data.get('password')

    if not username:
        return

    user_id_sendiri = karyawan.user_id if karyawan else None

    username_dipakai = User.objects.filter(username=username)

    if user_id_sendiri:
        username_dipakai = username_dipakai.exclude(pk=user_id_sendiri)

    if username_dipakai.exists():
        form.add_error('username', 'Username sudah digunakan oleh akun lain.')

    # Akun baru tanpa password tidak akan bisa login.
    if not user_id_sendiri and not password:
        form.add_error('password', 'Password wajib diisi untuk membuat akun login.')


@superuser_required
def karyawan_list(request):
    daftar_karyawan = Karyawan.objects.select_related('user').order_by('nama', 'id')
    context = {'daftar_karyawan': daftar_karyawan}
    return render(request, 'admin_panel/karyawan_list.html', context)


@superuser_required
def karyawan_create(request):
    if request.method == 'POST':
        form = KaryawanForm(request.POST)

        if form.is_valid():
            _cek_akun_login(form)

            if not form.errors:
                username = form.cleaned_data.get('username')
                password = form.cleaned_data.get('password')

                try:
                    with transaction.atomic():
                        karyawan = form.save(commit=False)

                        if username:
                            user = User.objects.create_user(username=username, password=password)
                            karyawan.user = user

                        karyawan.save()

                        # Karyawan yang dibuat dalam keadaan nonaktif
                        # tidak boleh punya akun login yang aktif.
                        karyawan.sinkronkan_akun_login()
                except IntegrityError:
                    messages.error(
                        request,
                        "Karyawan gagal disimpan karena ada data yang sama dengan data yang sudah ada."
                    )
                else:
                    messages.success(request, "Karyawan berhasil ditambahkan.")
                    return redirect('karyawan_list')
    else:
        form = KaryawanForm()

    return render(request, 'admin_panel/karyawan_form.html', {
        'form': form,
        'mode': 'create',
    })


@superuser_required
def karyawan_update(request, pk):
    karyawan = get_object_or_404(Karyawan, pk=pk)

    if request.method == 'POST':
        form = KaryawanForm(request.POST, instance=karyawan)

        if form.is_valid():
            _cek_akun_login(form, karyawan)

            if not form.errors:
                username = form.cleaned_data.get('username')
                password = form.cleaned_data.get('password')

                # Status aktif benar-benar diubah admin pada edit ini?
                aktif_berubah = 'aktif' in form.changed_data

                try:
                    with transaction.atomic():
                        karyawan = form.save(commit=False)

                        if username:
                            if karyawan.user_id:
                                user = karyawan.user
                                user.username = username

                                if password:
                                    user.set_password(password)

                                user.save()
                            else:
                                user = User.objects.create_user(username=username, password=password)
                                karyawan.user = user

                        karyawan.save()

                        # Nonaktif -> akun ikut nonaktif. Diaktifkan lagi -> akun
                        # ikut aktif (hanya kalau admin memang baru mengaktifkannya).
                        karyawan.sinkronkan_akun_login(
                            aktifkan_kembali=aktif_berubah and karyawan.aktif
                        )
                except IntegrityError:
                    messages.error(
                        request,
                        "Perubahan gagal disimpan karena ada data yang sama dengan data yang sudah ada."
                    )
                else:
                    messages.success(request, "Karyawan berhasil diperbarui.")
                    return redirect('karyawan_list')
    else:
        initial = {
            'username': karyawan.user.username if karyawan.user_id else ''
        }
        form = KaryawanForm(instance=karyawan, initial=initial)

    return render(request, 'admin_panel/karyawan_form.html', {
        'form': form,
        'mode': 'update',
        'karyawan': karyawan,
    })


@superuser_required
def karyawan_delete(request, pk):
    """
    TIDAK menghapus data. Karyawan hanya dinonaktifkan supaya riwayat absensi,
    penilaian, dan hasil SMART tetap utuh. Nama view dan URL sengaja
    dipertahankan agar urls.py dan template lama tetap jalan.

    Untuk mengaktifkan lagi: edit karyawan lalu centang "Aktif".
    """
    karyawan = get_object_or_404(Karyawan, pk=pk)

    if request.method != 'POST':
        return redirect('karyawan_list')

    if not karyawan.aktif:
        messages.warning(request, f"{karyawan.nama} sudah nonaktif.")
        return redirect('karyawan_list')

    with transaction.atomic():
        karyawan.nonaktifkan()

    pesan = (
        f"Karyawan {karyawan.nama} dinonaktifkan. "
        f"Data absensi dan penilaian tetap tersimpan."
    )

    if karyawan.user_id and not karyawan.user.is_superuser:
        pesan += " Akun login ikut dinonaktifkan."

    messages.success(request, pesan)
    return redirect('karyawan_list')